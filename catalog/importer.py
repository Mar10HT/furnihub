"""Vendor catalog importer.

Reads a vendor file (CSV / TSV / JSON array) with one row per *variant* and
upserts products and variants in batches with ``bulk_create(update_conflicts=True)``
(``INSERT ... ON CONFLICT DO UPDATE``). It is idempotent: the natural keys are
``(vendor, product sku)`` and ``(product, variant sku)``, so running the same
file twice updates rows instead of duplicating them.

Expected columns::

    sku, name, description, category, status, variant_sku, color, size, price, stock
"""
import csv
import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from .models import Product, Variant, Vendor

BATCH_SIZE = 5000
MAX_ERRORS_KEPT = 50
MAX_PRICE = Decimal("99999999.99")  # Variant.price is numeric(10, 2)
MAX_STOCK = 2_147_483_647           # PositiveIntegerField upper bound
ROW_ERRORS = (ValueError, TypeError, AttributeError, InvalidOperation)
REQUIRED = ("sku", "name", "price")
VALID_STATUS = {s.value for s in Product.Status}


@dataclass
class ImportResult:
    rows: int = 0
    products_created: int = 0
    products_updated: int = 0
    variants_created: int = 0
    variants_updated: int = 0
    skipped: int = 0
    duplicates: int = 0  # repeated variant rows inside a batch (last one wins)
    errors: list = field(default_factory=list)
    _seen_products: set = field(default_factory=set, repr=False)

    def error(self, line, message):
        self.skipped += 1
        if len(self.errors) < MAX_ERRORS_KEPT:
            self.errors.append(f"row {line}: {message}")


def read_rows(path, file_format):
    """Yield dicts lazily so a 50k-row file is never fully held as dicts."""
    path = Path(path)
    if file_format == Vendor.FileFormat.JSON:
        # NB: json.load reads the whole file; use CSV/TSV for very large feeds.
        with path.open(encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            raise ValueError("JSON file must contain an array of objects")
        yield from data
        return
    delimiter = "\t" if file_format == Vendor.FileFormat.TSV else ","
    with path.open(newline="", encoding="utf-8-sig") as fh:
        try:
            yield from csv.DictReader(fh, delimiter=delimiter)
        except csv.Error as exc:  # e.g. a field larger than the csv limit
            raise ValueError(f"CSV error {exc}") from exc


def _text(value, name, max_len):
    """Coerce a scalar to a clean string; reject containers and over-long values."""
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple, set)):
        raise ValueError(f"{name} must be a scalar")
    value = str(value).replace("\x00", "").strip()
    if len(value) > max_len:
        raise ValueError(f"{name} longer than {max_len} characters")  # never truncate SKUs silently
    return value


def clean_row(raw):
    """Validate/normalise one raw row. Raises ValueError with a readable message."""
    if not isinstance(raw, dict):
        raise ValueError("row is not an object")
    row = {str(k or "").strip().lower(): v for k, v in raw.items()}

    sku = _text(row.get("sku"), "sku", 64)
    name = _text(row.get("name"), "name", 255)
    if not sku:
        raise ValueError("missing sku")
    if not name:
        raise ValueError("missing name")
    raw_price = _text(row.get("price"), "price", 40)
    if not raw_price:
        raise ValueError("missing price")
    try:
        price = Decimal(raw_price).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError(f"invalid price {raw_price!r}")
    if not price.is_finite() or price < 0 or price > MAX_PRICE:
        raise ValueError(f"price out of range {raw_price!r}")

    raw_stock = _text(row.get("stock"), "stock", 20) or "0"
    try:
        stock_dec = Decimal(raw_stock)
    except InvalidOperation:
        raise ValueError(f"invalid stock {raw_stock!r}")
    # Range-check while it is still a Decimal: int("1e999999") would build a huge integer (CPU DoS).
    if not stock_dec.is_finite() or stock_dec < 0 or stock_dec > MAX_STOCK:
        raise ValueError(f"stock out of range {raw_stock!r}")
    if stock_dec != stock_dec.to_integral_value():
        raise ValueError(f"invalid stock {raw_stock!r}")
    stock = int(stock_dec)

    status = _text(row.get("status"), "status", 12).lower() or Product.Status.ACTIVE
    if status not in VALID_STATUS:
        raise ValueError(f"invalid status {status!r}")
    return {
        "sku": sku,
        "name": name,
        "description": _text(row.get("description"), "description", 20000),
        "category": _text(row.get("category"), "category", 80),
        "status": status,
        "variant_sku": _text(row.get("variant_sku"), "variant_sku", 64) or sku,
        "color": _text(row.get("color"), "color", 60),
        "size": _text(row.get("size"), "size", 60),
        "price": price,
        "stock": stock,
    }


def _flush(vendor, batch, result):
    """Upsert one batch of cleaned rows (a batch is one DB transaction)."""
    # De-duplicate inside the batch (last row wins): Postgres refuses an
    # ON CONFLICT DO UPDATE that touches the same key twice in one statement.
    products, variants = {}, {}
    for r in batch:
        products[r["sku"]] = r
        key = (r["sku"], r["variant_sku"])
        if key in variants:
            result.duplicates += 1
        variants[key] = r

    now = timezone.now()
    with transaction.atomic():
        known = dict(
            Product.objects.filter(vendor=vendor, sku__in=products)
            .values_list("sku", "content_locked")
        )
        # Products a human has curated keep their content; only variants refresh.
        to_write = [r for sku, r in sorted(products.items())
                    if not known.get(sku, False)]
        Product.objects.bulk_create(
            [
                Product(
                    vendor=vendor, sku=r["sku"], name=r["name"], description=r["description"],
                    category=r["category"], status=r["status"], updated_at=now,
                )
                for r in to_write
            ],
            update_conflicts=True,
            unique_fields=["vendor", "sku"],
            # `status` is deliberately not updated: archiving a product in the shop
            # must survive the next vendor sync. It only applies to new products.
            update_fields=["name", "description", "category", "updated_at"],
        )
        for sku in products:
            if sku in result._seen_products:
                continue
            result._seen_products.add(sku)
            if sku in known:
                result.products_updated += 1
            else:
                result.products_created += 1

        ids = dict(
            Product.objects.filter(vendor=vendor, sku__in=products).values_list("sku", "id")
        )
        existing_variants = set(
            Variant.objects.filter(product_id__in=ids.values()).values_list("product_id", "sku")
        )
        # Sorted writes: concurrent imports/checkouts lock rows in a consistent order.
        ordered = sorted(variants.items(), key=lambda kv: (ids[kv[0][0]], kv[0][1]))
        Variant.objects.bulk_create(
            [
                Variant(
                    product_id=ids[psku], sku=vsku, color=r["color"], size=r["size"],
                    price=r["price"], stock=r["stock"],
                )
                for (psku, vsku), r in ordered
            ],
            update_conflicts=True,
            unique_fields=["product", "sku"],
            update_fields=["color", "size", "price", "stock"],
        )
        updated = sum((ids[p], v) in existing_variants for p, v in variants)
        result.variants_updated += updated
        result.variants_created += len(variants) - updated


def import_file(vendor, path, batch_size=BATCH_SIZE, file_format=None):
    result = ImportResult()
    batch = []
    for line, raw in enumerate(read_rows(path, file_format or vendor.file_format), start=2):
        result.rows += 1
        try:
            batch.append(clean_row(raw))
        except ROW_ERRORS as exc:
            result.error(line, str(exc))
            continue
        if len(batch) >= batch_size:
            _flush(vendor, batch, result)
            batch = []
    if batch:
        _flush(vendor, batch, result)
    return result
