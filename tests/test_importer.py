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
    result = import_vendor_file.delay(vendor.id, str(write(tmp_path, CSV)))
    assert result.get()["products"] == [2, 0]
    assert Product.objects.count() == 2


def test_command_async_flag_queues_task(tmp_path, settings):
    settings.CELERY_TASK_ALWAYS_EAGER = True
    out = StringIO()
    call_command("import_vendor", str(write(tmp_path, CSV)), "--vendor", "Async", "--async", stdout=out)
    assert "Queued import task" in out.getvalue() and Product.objects.count() == 2
