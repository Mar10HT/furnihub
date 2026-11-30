import json
from io import StringIO

import pytest
from django.core.management import call_command

from catalog.importer import import_file
from catalog.models import Product, Variant

pytestmark = pytest.mark.django_db

HEADER = "sku,name,description,category,status,variant_sku,color,size,price,stock\n"
CSV = HEADER + (
    "S1,Sofa Oslo,Comodo,sofas,active,S1-A,gris,180 cm,499.90,4\n"
    "S1,Sofa Oslo,Comodo,sofas,active,S1-B,azul,180 cm,519.90,2\n"
    "T1,Mesa Roble,,mesas,active,,roble,120x60,250.00,7\n"
)


def write(tmp_path, text, name="v.csv"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_import_creates_products_and_variants(vendor, tmp_path):
    r = import_file(vendor, write(tmp_path, CSV))
    assert (r.rows, r.products_created, r.variants_created, r.skipped) == (3, 2, 3, 0)
    assert Product.objects.count() == 2 and Variant.objects.count() == 3
    # variant_sku falls back to the product sku
    assert Variant.objects.get(product__sku="T1").sku == "T1"


def test_import_is_idempotent(vendor, tmp_path):
    path = write(tmp_path, CSV)
    import_file(vendor, path)
    r = import_file(vendor, path)
    assert Product.objects.count() == 2 and Variant.objects.count() == 3
    assert (r.products_created, r.products_updated) == (0, 2)
    assert (r.variants_created, r.variants_updated) == (0, 3)


def test_second_run_updates_changed_values(vendor, tmp_path):
    import_file(vendor, write(tmp_path, CSV))
    changed = CSV.replace("499.90,4", "399.90,9").replace("Sofa Oslo", "Sofa Oslo v2")
    import_file(vendor, write(tmp_path, changed))
    v = Variant.objects.get(sku="S1-A")
    assert (str(v.price), v.stock) == ("399.90", 9)
    assert Product.objects.get(sku="S1").name == "Sofa Oslo v2"


def test_invalid_rows_are_skipped_and_reported(vendor, tmp_path):
    bad = CSV + (
        "X1,,,sofas,active,X1-A,,,10,1\n"        # missing name
        "X2,Algo,,sofas,active,X2-A,,,abc,1\n"   # bad price
        "X3,Algo,,sofas,active,X3-A,,,10,-3\n"   # negative stock
        "X4,Algo,,sofas,bogus,X4-A,,,10,1\n"     # bad status
    )
    r = import_file(vendor, write(tmp_path, bad))
    assert r.skipped == 4 and Product.objects.count() == 2
    assert "missing name" in r.errors[0]


def test_batches_and_duplicates_within_a_batch(vendor, tmp_path):
    rows = "".join(f"P{i % 10},Prod {i % 10},,c,active,V{i},,,{i}.00,{i}\n" for i in range(100))
    dup = "P0,Prod 0 dup,,c,active,V0,,,1.00,1\n"  # same variant key twice in one batch
    r = import_file(vendor, write(tmp_path, HEADER + rows + dup), batch_size=30)
    assert Product.objects.count() == 10 and Variant.objects.count() == 100
    assert r.rows == 101


def test_json_format(vendor, tmp_path):
    vendor.file_format = "json"
    vendor.save()
    data = [{"sku": "J1", "name": "Silla", "price": "35.5", "stock": 3, "category": "sillas"}]
    r = import_file(vendor, write(tmp_path, json.dumps(data), "v.json"))
    assert r.products_created == 1 and Variant.objects.get().price == 35.5


def test_management_command(tmp_path):
    path = write(tmp_path, CSV)
    out = StringIO()
    call_command("import_vendor", str(path), "--vendor", "Nuevo", stdout=out)
    call_command("import_vendor", str(path), "--vendor", "Nuevo", stdout=out)
    assert Product.objects.count() == 2
    assert "products: +0 ~2" in out.getvalue().splitlines()[-1]


def test_celery_task_runs_import(vendor, tmp_path, settings):
    from catalog.tasks import import_vendor_file

    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.IMPORT_DIR = tmp_path.resolve()
    result = import_vendor_file.delay(vendor.id, str(write(tmp_path, CSV)))
    assert result.get()["products"] == [2, 0]
    assert Product.objects.count() == 2


def test_command_async_flag_queues_task(tmp_path, settings):
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.IMPORT_DIR = tmp_path.resolve()
    out = StringIO()
    call_command("import_vendor", str(write(tmp_path, CSV)), "--vendor", "Async", "--async", stdout=out)
    assert "Queued import task" in out.getvalue() and Product.objects.count() == 2


# ---- hardening (found in review) -------------------------------------------

def test_weird_values_skip_only_their_row(vendor, tmp_path):
    bad = HEADER + (
        "N1,Nan,,c,active,N1-A,,,NaN,1\n"
        "N2,Inf,,c,active,N2-A,,,Infinity,1\n"
        "N3,Big,,c,active,N3-A,,,99999999.999,1\n"
        "N4,Stock,,c,active,N4-A,,,10,99999999999\n"
        "N5,Frac,,c,active,N5-A,,,10,3.9\n"
        "N6,Nul\x00byte,,c,active,N6-A,,,10,1\n"
        "OK,Good,,c,active,OK-A,,,10.50,2\n"
    )
    r = import_file(vendor, write(tmp_path, bad))
    assert r.skipped == 5 and Product.objects.filter(sku__in=["OK", "N6"]).count() == 2
    assert Product.objects.get(sku="N6").name == "Nulbyte"  # NUL stripped, not a DB error


def test_overlong_sku_is_rejected_not_truncated(vendor, tmp_path):
    r = import_file(vendor, write(tmp_path, HEADER + f"{'X' * 70},Name,,c,active,V,,,1,1\n"))
    assert r.skipped == 1 and "sku longer" in r.errors[0] and Product.objects.count() == 0


def test_json_with_numbers_bom_and_bad_rows(vendor, tmp_path):
    vendor.file_format = "json"
    vendor.save()
    data = [{"sku": 123, "name": 456, "price": 9.5, "stock": 4, "category": 5}, "oops", [1]]
    path = tmp_path / "v.json"
    path.write_text(json.dumps(data), encoding="utf-8-sig")  # BOM
    r = import_file(vendor, path)
    assert (r.products_created, r.skipped) == (1, 2)
    assert Product.objects.get().sku == "123"


def test_reimport_keeps_status_and_curated_content(vendor, tmp_path):
    path = write(tmp_path, CSV)
    import_file(vendor, path)
    p = Product.objects.get(sku="S1")
    p.status = "archived"
    p.description, p.category, p.content_locked = "AI clean", "sofas", True
    p.save()
    Variant.objects.filter(sku="S1-A").update(stock=0)

    import_file(vendor, path)
    p.refresh_from_db()
    assert p.status == "archived"                      # vendor sync can't un-archive
    assert (p.description, p.content_locked) == ("AI clean", True)
    assert Variant.objects.get(sku="S1-A").stock == 4  # but prices/stock still sync
    assert Product.objects.get(sku="T1").status == "active"


def test_counts_are_exact_across_batch_boundaries(vendor, tmp_path):
    rows = "".join(f"P1,Prod,,c,active,V{i},,,1.00,1\n" for i in range(4))
    r = import_file(vendor, write(tmp_path, HEADER + rows), batch_size=2)
    assert (r.products_created, r.products_updated, r.variants_created) == (1, 0, 4)


def test_duplicate_variant_rows_are_reported(vendor, tmp_path):
    dup = HEADER + "P1,Prod,,c,active,V1,,,1.00,1\nP1,Prod,,c,active,V1,,,2.00,5\n"
    r = import_file(vendor, write(tmp_path, dup))
    assert r.duplicates == 1 and Variant.objects.get().stock == 5


def test_command_format_resolution_and_all_rows_skipped(tmp_path):
    from django.core.management.base import CommandError

    call_command("import_vendor", str(write(tmp_path, CSV)), "--vendor", "V")  # vendor = csv
    tsv = write(tmp_path, CSV.replace(",", "\t"), "other.tsv")
    out = StringIO()
    call_command("import_vendor", str(tsv), "--vendor", "V", stdout=out)       # extension wins
    assert "skipped: 0" in out.getvalue()
    from catalog.models import Vendor
    assert Vendor.objects.get(name="V").file_format == "csv"                   # not persisted
    with pytest.raises(CommandError, match="Every row was skipped"):
        call_command("import_vendor", str(tsv), "--vendor", "V", "--format", "csv")


def test_command_rejects_non_utf8(tmp_path):
    from django.core.management.base import CommandError

    p = tmp_path / "latin.csv"
    p.write_bytes((HEADER + "S9,Sof\xe1,,c,active,S9-A,,,1,1\n").encode("latin-1"))
    with pytest.raises(CommandError, match="UTF-8"):
        call_command("import_vendor", str(p), "--vendor", "V")


def test_async_task_refuses_paths_outside_import_dir(vendor, tmp_path, settings):
    from catalog.tasks import import_vendor_file

    safe = tmp_path / "safe"
    safe.mkdir()
    settings.IMPORT_DIR = safe.resolve()
    outside = write(tmp_path, CSV)
    with pytest.raises(ValueError, match="outside the import directory"):
        import_vendor_file(vendor.id, str(outside))
    (safe / "link.csv").symlink_to(outside)
    with pytest.raises(ValueError, match="outside"):
        import_vendor_file(vendor.id, "link.csv")


def test_huge_exponent_stock_is_rejected_fast(vendor, tmp_path):
    import time

    t = time.perf_counter()
    r = import_file(vendor, write(tmp_path, HEADER + "E1,Exp,,c,active,E1-A,,,1,1e9999999\n"))
    assert r.skipped == 1 and time.perf_counter() - t < 1


def test_oversized_csv_field_is_a_clean_error(tmp_path):
    import csv as _csv
    from django.core.management.base import CommandError

    _csv.field_size_limit(1000)
    try:
        p = write(tmp_path, HEADER + f"B1,{'x' * 5000},,c,active,B1-A,,,1,1\n")
        with pytest.raises(CommandError, match="Could not read"):
            call_command("import_vendor", str(p), "--vendor", "V")
    finally:
        _csv.field_size_limit(131072)
