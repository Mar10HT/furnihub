from datetime import datetime, timezone
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from orders.models import Order, OrderItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client():
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("boss", password="x", is_staff=True))
    return c


def order(day, status, lines):
    o = Order.objects.create(email="a@b.com", status=status,
                             total=sum(v.price * q for v, q in lines))
    Order.objects.filter(pk=o.pk).update(created_at=datetime(2026, 11, day, 12, tzinfo=timezone.utc))
    for v, q in lines:
        OrderItem.objects.create(order=o, variant=v, sku=v.sku, name=v.product.name,
                                 unit_price=v.price, quantity=q)
    return o


@pytest.fixture
def sales(make_product):
    sofa = make_product(sku="SOFA", name="Sofa", prices=(100,)).variants.get()
    mesa = make_product(sku="MESA", name="Mesa", prices=(40,)).variants.get()
    order(1, "paid", [(sofa, 2), (mesa, 1)])      # 240
    order(1, "shipped", [(mesa, 1)])              # 40
    order(2, "paid", [(sofa, 1)])                 # 100
    order(2, "pending", [(sofa, 50)])             # must be ignored
    return sofa, mesa


def test_sales_by_day(admin_client, sales):
    data = admin_client.get("/api/reports/sales-by-day/").json()
    assert data == [
        {"day": "2026-11-01", "orders": 2, "revenue": "280.00"},
        {"day": "2026-11-02", "orders": 1, "revenue": "100.00"},
    ]


def test_sales_by_day_date_range(admin_client, sales):
    data = admin_client.get("/api/reports/sales-by-day/", {"from": "2026-11-02"}).json()
    assert [d["day"] for d in data] == ["2026-11-02"]


def test_top_products_excludes_pending_and_ranks_by_units(admin_client, sales):
    data = admin_client.get("/api/reports/top-products/").json()
    assert [(p["product_sku"], p["units"], Decimal(p["revenue"])) for p in data] == [
        ("SOFA", 3, Decimal("300.00")),
        ("MESA", 2, Decimal("80.00")),
    ]
    assert len(admin_client.get("/api/reports/top-products/", {"limit": 1}).json()) == 1


def test_each_report_is_a_single_query(admin_client, sales):
    for url in ("/api/reports/sales-by-day/", "/api/reports/top-products/"):
        with CaptureQueriesContext(connection) as ctx:
            admin_client.get(url)
        assert len(ctx) == 1  # force_authenticate: no session/user queries


def test_reports_are_staff_only(sales):
    assert APIClient().get("/api/reports/sales-by-day/").status_code in (401, 403)


def test_bad_date_is_400(admin_client):
    assert admin_client.get("/api/reports/sales-by-day/", {"from": "nope"}).status_code == 400


def test_date_range_is_inclusive_on_both_ends(admin_client, sales):
    data = admin_client.get("/api/reports/sales-by-day/", {"from": "2026-11-01", "to": "2026-11-01"}).json()
    assert [d["day"] for d in data] == ["2026-11-01"]


def test_inverted_range_is_400(admin_client):
    r = admin_client.get("/api/reports/sales-by-day/", {"from": "2026-11-05", "to": "2026-11-01"})
    assert r.status_code == 400


def test_non_staff_user_is_forbidden():
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("shopper", password="x"))
    assert c.get("/api/reports/top-products/").status_code == 403


def test_empty_reports_return_empty_lists(admin_client):
    assert admin_client.get("/api/reports/sales-by-day/").json() == []
    assert admin_client.get("/api/reports/top-products/").json() == []
