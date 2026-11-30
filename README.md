# furnihub

[![CI](https://github.com/Mar10HT/furnihub/actions/workflows/ci.yml/badge.svg)](https://github.com/Mar10HT/furnihub/actions/workflows/ci.yml)

A small furniture e-commerce backend: **catalog API, vendor imports, atomic checkout, AI-assisted
product cleanup and sales reports.** Django + DRF + PostgreSQL, tested with pytest.

It is intentionally small, but it touches the same problems as a real catalog platform: keeping a
large catalog in sync with supplier files, never overselling stock, and using an LLM without letting
it write to production data unsupervised.

## Run it (one command)

```bash
docker compose up --build
```

API at http://localhost:8000/api/ · admin at http://localhost:8000/admin/
(`docker compose exec web python manage.py createsuperuser` to log in).

> The compose file starts Postgres, Redis, the web app and a Celery worker. I could not run Docker in
> the environment where this was built, so the compose setup is untested; everything else (the
> app, the migrations and all tests) was run against a real PostgreSQL 16.

### Without Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # then export its variables (DJANGO_DEBUG=1 for local use, POSTGRES_*, ...)
python manage.py migrate
python manage.py runserver
pytest                      # needs a reachable Postgres
```

Set `ANTHROPIC_API_KEY` to enable the AI endpoint (it returns 503 without one).

Secure by default: with `DJANGO_DEBUG` unset the app runs with `DEBUG=False`, only `localhost` allowed and
refuses to start without `DJANGO_SECRET_KEY` and `PAYMENT_GATEWAY` (the fake gateway approves everything,
so it is only the default in local development). Compose sets `DJANGO_DEBUG=1` for local development.

## What is in here

| Area | Where | Endpoints / commands |
|---|---|---|
| Catalog API | `catalog/` | `GET /api/products/`, `/api/products/{id}/`, `/api/vendors/` |
| Vendor importer | `catalog/importer.py` | `python manage.py import_vendor file.csv --vendor "Name"` |
| Carts and checkout | `orders/` | `POST /api/carts/`, `/items/`, `/checkout/`, `GET /api/orders/{id}/` |
| AI cleanup | `ai/` | `POST /api/ai/drafts/`, `/{id}/approve/`, `/{id}/reject/` (staff) |
| Reports | `reports/` | `GET /api/reports/sales-by-day/`, `/top-products/` (staff) |

Models: `Vendor`, `Product`, `Variant`, `Cart`/`CartItem`, `Order`/`OrderItem`
(`pending → paid → shipped`), `ProductDraft`.

### 1. Catalog API
Filters `?category=` `?vendor=<id>` `?min_price=` `?max_price=`, search `?search=` (name, SKU,
description), ordering `?ordering=min_price`, pagination `?page=&page_size=` (max 100). Only `active`
products are public.

![Catalog list](docs/screenshots/catalog-list.png)
![Product detail](docs/screenshots/product-detail.png)

### 2. Vendor importer
```bash
python scripts/generate_vendor_csv.py data/vendor.csv --rows 50000
python manage.py import_vendor data/vendor.csv --vendor "Maderas del Sur"
```
Measured on a laptop-class container with local Postgres, 50,000 rows (16,644 products):

```
50000 rows in 5.2s | products: +16644 ~4 | variants: +50000 ~0 | skipped: 0   # first run
50000 rows in 5.5s | products: +0 ~16648  | variants: +0 ~50000 | skipped: 0   # second run: no duplicates
```
(The `~4` on the first run are products whose variants straddle two batches.)

Add `--async` to queue it on Celery (the file must live under `IMPORT_DIR`, default `./data`).
CSV, TSV and JSON are supported; the format is the `--format` flag, else the file extension, else the
vendor's default.

Import rules worth knowing:
- A bad row (NaN price, overflowing stock, non-text JSON values, over-long SKU...) is skipped and reported;
  it never aborts the file. The command exits non-zero if *every* row is skipped.
- `status` only applies to new products, so archiving a product in the shop survives the next sync.
- Products whose AI cleanup was approved (`content_locked`) keep their name/description/category; their
  variants (price, stock) still sync.
- Rows are written in key order so imports and checkouts lock rows consistently.

### 3. Checkout
`orders.services.checkout()` runs in **one transaction**:
1. lock the cart row (a double submit serialises and the second one finds an empty cart);
2. lock the variant rows with `SELECT ... FOR UPDATE`, ordered by id to avoid deadlocks;
3. verify stock against the *locked* values and fail with a per-item report (HTTP 409) before
   changing anything;
4. decrement stock, create the order with price/name snapshots, charge the (fake) gateway.

A declined card (token `tok_fail`, HTTP 402) rolls back the stock and the order too. Checkout also re-checks
that every product is still active (409 otherwise) and only clears the cart items it charged for.

**Idempotency.** Send an `Idempotency-Key` header and a retry (timeout, double click) returns the order the
first request created instead of charging again. A parallel duplicate waits on the cart lock and then sees
the first request's order; a failed attempt leaves no order, so retrying with the same key just works; the
same key with a different cart is a 409. The key is optional: without it a second checkout of an emptied
cart is still a 400. (`tests/test_checkout.py` includes a threaded duplicate-request test that fails when the
cart lock is removed.)
`tests/test_checkout.py` has a threaded test (10 buyers, 3 units → exactly 3 succeed, stock ends at
0). I checked that test fails when the locks are removed, so it does detect the race.

```bash
curl -X POST localhost:8000/api/carts/                                   # -> {"id": "<uuid>"}
curl -X POST localhost:8000/api/carts/<id>/items/ -H 'Content-Type: application/json' \
     -d '{"variant": 1, "quantity": 2}'
curl -X POST localhost:8000/api/carts/<id>/checkout/ -H 'Content-Type: application/json' \
     -d '{"email": "me@example.com", "payment_token": "tok_ok"}'   # tok_fail = declined card
# the response carries a `public_id`; GET /api/orders/<public_id>/ (orders are not listable or guessable)
# retry-safe: repeat the same call with the same header and you get the same order (HTTP 200,
# `Idempotent-Replayed: true`), no second charge:
#   -H 'Idempotency-Key: 5b0e7c6e-0d0e-4a0b-9c52-1f6d8a7f9a11'
```

### 4. AI cleanup (Claude)
> **Optional and not exercised against the real API.** The feature is disabled (503) unless `ANTHROPIC_API_KEY`
> is set, and it was tested only with a mocked Anthropic client (the tests also check the request against the
> real SDK signature).

`POST /api/ai/drafts/ {"product": <id>}` sends the product's dirty data to Claude and stores the
answer (clean description, suggested category, normalised attributes, confidence, issues for the
reviewer) as a **pending draft**. A staff user approves (optionally editing) or rejects it; only
approval writes to the product.

Decisions:
- **Human in the loop.** The model suggests, a person decides. Drafts keep the raw input for audit.
- **Structured output** with a JSON schema (`output_config.format`), plus server-side re-validation
  before anything is stored. Unusable output (bad JSON, refusal, truncation) returns 502 and stores
  nothing.
- **No invented specs.** Unknown attributes must be `null`; contradictions go to `issues`.
- **Vendor text is untrusted.** It travels as JSON data in the user turn, never in the system prompt;
  `<`, `>` and `&` are escaped so it cannot close the `<product_data>` block, and the model is told to
  ignore instructions inside it (covered by tests).
- **Output is re-validated field by field** (types, ranges, whitelisted attributes, HTML stripped), and
  approval refuses a draft if the product changed since it was generated. Approving sets
  `content_locked` so the next vendor import keeps the reviewed text. One pending draft per product.
- **Server-side fallbacks** are enabled so a safety-classifier refusal retries on a fallback model.
- Model is configurable (`ANTHROPIC_MODEL`, default `claude-opus-5-5`); the tests mock the client.

### 5. Reports
Staff-only, one aggregated query each (`TruncDate` + `Sum`/`Count`; a test asserts a single SQL
statement). Pending orders are not counted as revenue; money is returned as strings.

![Sales by day](docs/screenshots/report-sales-by-day.png)
![Top products](docs/screenshots/report-top-products.png)

## Quality notes
- **Indexes** on what is filtered: `(status, category)`, `(vendor, status)`, `name`, variant `price`,
  `(order status, created_at)`; unique `(vendor, sku)` and `(product, sku)` power the importer's upsert.
- **No N+1:** listing annotates min/max price and stock in one query with `select_related`; detail uses
  `prefetch_related`. Tests assert the query count is constant as the catalog grows.
- **Tests:** `pytest` → 104 tests covering the importer (idempotency, invalid rows, batching, JSON,
  Celery), checkout (success, insufficient stock, payment failure, concurrency, HTTP codes), the AI
  endpoint with a mocked Anthropic client, the catalog API and the reports.

## Hardening done in review
API bodies are capped at 64 KB and absurdly nested JSON returns 400; anonymous/user/checkout throttling is on
(`120/min`, `600/min`, `10/min`); staff routes use session auth only (no HTTP Basic password guessing);
importer stock/price values are bounded before conversion (no exponent CPU bombs); the Celery task only reads
under `IMPORT_DIR`; one pending AI draft per product is enforced by a partial unique index.

## Trade-offs and what I would do next
- Deployment hardening is not done: the Dockerfile runs as root with the dev server and dev dependencies,
  compose uses `DEBUG=1` and a default Postgres password, and there is no HSTS/secure-cookie config
  (`manage.py check --deploy`). Throttle counters live in the per-process cache; use Redis in production.
- The fake payment is charged **inside** the DB transaction, which is simple and all-or-nothing but
  holds row locks during the call. With a real gateway I would reserve stock + create a `pending`
  order, charge outside the transaction, then confirm or release (this is why `pending` exists).
- Search uses `icontains`. At real scale: Postgres full-text or `pg_trgm` GIN indexes.
- Products or variants that disappear from a vendor file are not deactivated or zeroed (the import is an
  upsert, not a mirror). A "sync" mode would be the next step. The import also writes the file's absolute
  `stock`, so units sold since the file was produced are restocked; a delta policy would be safer.
- The idempotency key is optional and is not bound to the request body (only to the cart). Stripe-style
  fingerprinting of the payload, and expiring old keys, would be the next step.
- JSON feeds are read whole (CSV/TSV stream); use JSON Lines/`ijson` for very large JSON.
- Carts are anonymous (UUID in the URL) and orders are read through an unguessable `public_id`; there is
  no customer auth, no throttling, and staff endpoints use DRF's default session/basic authentication.
- The AI endpoint is synchronous; at volume it should be a Celery task or the Batch API.
