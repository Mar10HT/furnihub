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
    errors: list = field(default_factory=list)

    def error(self, line, message):
        self.skipped += 1
        if len(self.errors) < MAX_ERRORS_KEPT:
            self.errors.append(f"row {line}: {message}")


def read_rows(path, file_format):
    """Yield dicts lazily so a 50k-row file is never fully held as dicts."""
    path = Path(path)
    if file_format == Vendor.FileFormat.JSON:
        with path.open(encoding="utf-8") as fh:
            yield from json.load(fh)
        return
    delimiter = "\t" if file_format == Vendor.FileFormat.TSV else ","
    with path.open(newline="", encoding="utf-8-sig") as fh:
        yield from csv.DictReader(fh, delimiter=delimiter)


def clean_row(raw):
    """Validate/normalise one raw row. Raises ValueError with a readable message."""
    row = {(k or "").strip().lower(): (v if v is not None else "") for k, v in raw.items()}
    row = {k: (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
    for col in REQUIRED:
        if row.get(col) in (None, ""):
            raise ValueError(f"missing {col}")
    try:
        price = Decimal(str(row["price"]))
    except InvalidOperation:
        raise ValueError(f"invalid price {row['price']!r}")
    if price < 0 or price >= Decimal("100000000"):
        raise ValueError(f"price out of range {price}")
    try:
        stock = int(row.get("stock") or 0)
    except (TypeError, ValueError):
        raise ValueError(f"invalid stock {row.get('stock')!r}")
    if stock < 0:
        raise ValueError("negative stock")
    status = (row.get("status") or Product.Status.ACTIVE).lower()
    if status not in VALID_STATUS:
        raise ValueError(f"invalid status {status!r}")
    return {
        "sku": row["sku"][:64],
        "name": row["name"][:255],
        "description": row.get("description", ""),
        "category": row.get("category", "")[:80],
        "status": status,
        "variant_sku": (row.get("variant_sku") or row["sku"])[:64],
        "color": row.get("color", "")[:60],
        "size": row.get("size", "")[:60],
        "price": price.quantize(Decimal("0.01")),
        "stock": stock,
    }


def _flush(vendor, batch, result):
    """Upsert one batch of cleaned rows (a batch is one DB transaction)."""
    # De-duplicate inside the batch (last row wins): Postgres refuses an
    # ON CONFLICT DO UPDATE that touches the same key twice in one statement.
    products, variants = {}, {}
    for r in batch:
        products[r["sku"]] = r
        variants[(r["sku"], r["variant_sku"])] = r

    now = timezone.now()
    with transaction.atomic():
        existing = set(
            Product.objects.filter(vendor=vendor, sku__in=products).values_list("sku", flat=True)
        )
        Product.objects.bulk_create(
            [
                Product(
                    vendor=vendor, sku=r["sku"], name=r["name"], description=r["description"],
                    category=r["category"], status=r["status"], updated_at=now,
                )
                for r in products.values()
            ],
            update_conflicts=True,
            unique_fields=["vendor", "sku"],
            update_fields=["name", "description", "category", "status", "updated_at"],
        )
        result.products_created += len(products) - len(existing)
        result.products_updated += len(existing)

        ids = dict(
            Product.objects.filter(vendor=vendor, sku__in=products).values_list("sku", "id")
        )
        existing_variants = set(
            Variant.objects.filter(product_id__in=ids.values()).values_list("product_id", "sku")
        )
        Variant.objects.bulk_create(
            [
                Variant(
                    product_id=ids[psku], sku=vsku, color=r["color"], size=r["size"],
                    price=r["price"], stock=r["stock"],
                )
                for (psku, vsku), r in variants.items()
            ],
            update_conflicts=True,
            unique_fields=["product", "sku"],
            update_fields=["color", "size", "price", "stock"],
        )
        updated = sum((ids[p], v) in existing_variants for p, v in variants)
        result.variants_updated += updated
        result.variants_created += len(variants) - updated


def import_file(vendor, path, batch_size=BATCH_SIZE):
    result = ImportResult()
    batch = []
    for line, raw in enumerate(read_rows(path, vendor.file_format), start=2):
        result.rows += 1
        try:
            batch.append(clean_row(raw))
        except ValueError as exc:
            result.error(line, str(exc))
            continue
        if len(batch) >= batch_size:
            _flush(vendor, batch, result)
            batch = []
    if batch:
        _flush(vendor, batch, result)
    return result
