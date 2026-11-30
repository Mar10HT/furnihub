import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from catalog.models import Vendor

pytestmark = pytest.mark.django_db
URL = "/api/products/"


@pytest.fixture
def client():
    return APIClient()


def names(resp):
    return [p["name"] for p in resp.json()["results"]]


def test_list_and_detail(client, make_product):
    p = make_product(prices=(100, 150))
    resp = client.get(URL)
    assert resp.status_code == 200
    item = resp.json()["results"][0]
    assert item["min_price"] == "100.00" and item["max_price"] == "150.00"
    assert item["in_stock"] is True

    detail = client.get(f"{URL}{p.id}/").json()
    assert len(detail["variants"]) == 2
    assert detail["vendor"]["name"] == "Maderas del Sur"


def test_only_active_products_are_public(client, make_product):
    make_product(sku="A", name="Visible")
    make_product(sku="B", name="Hidden", status="draft")
    assert names(client.get(URL)) == ["Visible"]


def test_filter_by_category_and_vendor(client, make_product):
    other = Vendor.objects.create(name="Otro")
    make_product(sku="A", name="Sofa", category="sofas")
    make_product(sku="B", name="Mesa", category="tables")
    make_product(sku="C", name="Mesa otro", category="tables", vendor=other)
    assert names(client.get(URL, {"category": "TABLES"})) == ["Mesa", "Mesa otro"]
    assert names(client.get(URL, {"category": "tables", "vendor": other.id})) == ["Mesa otro"]


def test_filter_by_price_range(client, make_product):
    make_product(sku="A", name="Cheap", prices=(50,))
    make_product(sku="B", name="Mid", prices=(100, 300))
    make_product(sku="C", name="Pricey", prices=(900,))
    assert names(client.get(URL, {"max_price": 60})) == ["Cheap"]
    assert names(client.get(URL, {"min_price": 800})) == ["Pricey"]
    assert names(client.get(URL, {"min_price": 200, "max_price": 400})) == ["Mid"]


def test_search_and_ordering(client, make_product):
    make_product(sku="A", name="Sofa Oslo", prices=(500,))
    make_product(sku="B", name="Silla Roble", description="madera de roble", prices=(80,))
    assert names(client.get(URL, {"search": "roble"})) == ["Silla Roble"]
    assert names(client.get(URL, {"ordering": "min_price"})) == ["Silla Roble", "Sofa Oslo"]


def test_pagination(client, make_product):
    for i in range(7):
        make_product(sku=f"S{i}", name=f"P{i}")
    data = client.get(URL, {"page_size": 3}).json()
    assert data["count"] == 7 and len(data["results"]) == 3 and data["next"]
    assert len(client.get(URL, {"page_size": 3, "page": 3}).json()["results"]) == 1


def test_list_has_constant_query_count(client, make_product):
    """No N+1: the number of queries must not grow with the number of products."""
    make_product(sku="A")
    with CaptureQueriesContext(connection) as small:
        client.get(URL)
    for i in range(10):
        make_product(sku=f"X{i}", prices=(10, 20, 30))
    with CaptureQueriesContext(connection) as big:
        client.get(URL)
    assert len(big) == len(small)


def test_detail_has_constant_query_count(client, make_product):
    p = make_product(prices=(1, 2, 3, 4, 5))
    with CaptureQueriesContext(connection) as ctx:
        client.get(f"{URL}{p.id}/")
    assert len(ctx) <= 3  # product(+vendor join) + variants prefetch (+count)


def test_price_range_must_match_a_single_variant(client, make_product):
    make_product(sku="A", name="Split", prices=(10, 100))   # nothing between 40 and 60
    make_product(sku="B", name="Hit", prices=(10, 50))
    assert names(client.get(URL, {"min_price": 40, "max_price": 60})) == ["Hit"]
    assert names(client.get(URL, {"min_price": 40})) == ["Split", "Hit"]  # 100 / 50 are >= 40


def test_ordering_is_stable_across_pages_and_nulls_go_last(client, make_product):
    for i in range(6):
        make_product(sku=f"T{i}", name=f"Tied {i}", prices=(50,))  # identical prices
    make_product(sku="N", name="No variants", prices=())
    seen = []
    for page in (1, 2, 3):
        r = client.get(URL, {"ordering": "-min_price", "page_size": 3, "page": page})
        if r.status_code == 200:
            seen += names(r)
    assert len(seen) == len(set(seen)) == 7          # no repeats, no gaps
    assert seen[-1] == "No variants"                 # NULL price last, even when descending
