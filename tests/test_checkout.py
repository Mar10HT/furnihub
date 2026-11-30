import threading
from decimal import Decimal

import pytest
from django import db
from rest_framework.test import APIClient

from catalog.models import Variant
from orders.models import Cart, CartItem, Order
from orders.services import EmptyCart, InsufficientStock, PaymentFailed, checkout

pytestmark = pytest.mark.django_db


def cart_with(*pairs):
    cart = Cart.objects.create()
    for variant, qty in pairs:
        CartItem.objects.create(cart=cart, variant=variant, quantity=qty)
    return cart


def test_checkout_creates_paid_order_and_decrements_stock(make_product):
    a = make_product(sku="A", prices=(100,), stock=5).variants.get()
    b = make_product(sku="B", prices=(50,), stock=2).variants.get()
    cart = cart_with((a, 2), (b, 1))

    order = checkout(cart.id, "x@y.com", "tok_ok")

    assert order.status == Order.Status.PAID
    assert order.total == Decimal("250.00")
    assert order.payment_reference.startswith("fake_")
    assert order.items.count() == 2
    a.refresh_from_db(), b.refresh_from_db()
    assert (a.stock, b.stock) == (3, 1)
    assert cart.items.count() == 0


def test_order_items_snapshot_price(make_product):
    v = make_product(prices=(100,), stock=5).variants.get()
    order = checkout(cart_with((v, 1)).id, "x@y.com", "tok_ok")
    v.price = 999
    v.save()
    assert order.items.get().unit_price == Decimal("100.00")


def test_insufficient_stock_fails_cleanly(make_product):
    a = make_product(sku="A", stock=5).variants.get()
    b = make_product(sku="B", stock=1).variants.get()
    cart = cart_with((a, 2), (b, 3))

    with pytest.raises(InsufficientStock) as exc:
        checkout(cart.id, "x@y.com", "tok_ok")

    assert exc.value.shortages == [
        {"variant": b.id, "sku": b.sku, "requested": 3, "available": 1}
    ]
    a.refresh_from_db(), b.refresh_from_db()
    assert (a.stock, b.stock) == (5, 1)          # nothing was decremented
    assert Order.objects.count() == 0            # no order left behind
    assert cart.items.count() == 2               # cart is intact so the user can fix it


def test_payment_failure_rolls_back_stock_and_order(make_product):
    v = make_product(stock=5).variants.get()
    cart = cart_with((v, 2))
    with pytest.raises(PaymentFailed):
        checkout(cart.id, "x@y.com", "tok_fail")
    v.refresh_from_db()
    assert v.stock == 5 and Order.objects.count() == 0 and cart.items.count() == 1


def test_empty_cart():
    with pytest.raises(EmptyCart):
        checkout(Cart.objects.create().id, "x@y.com", "tok_ok")


def test_checkout_twice_does_not_double_charge(make_product):
    v = make_product(stock=5).variants.get()
    cart = cart_with((v, 2))
    checkout(cart.id, "x@y.com", "tok_ok")
    with pytest.raises(EmptyCart):
        checkout(cart.id, "x@y.com", "tok_ok")
    v.refresh_from_db()
    assert v.stock == 3


@pytest.mark.django_db(transaction=True)
def test_concurrent_checkouts_never_oversell(make_product):
    """10 buyers race for 3 units: exactly 3 succeed and stock ends at 0, never negative."""
    v = make_product(stock=3).variants.get()
    carts = [cart_with((v, 1)).id for _ in range(10)]
    outcomes, barrier = [], threading.Barrier(len(carts))

    def buy(cart_id):
        try:
            barrier.wait()
            checkout(cart_id, "x@y.com", "tok_ok")
            outcomes.append("ok")
        except InsufficientStock:
            outcomes.append("no_stock")
        finally:
            db.connections.close_all()

    threads = [threading.Thread(target=buy, args=(c,)) for c in carts]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert sorted(outcomes) == ["no_stock"] * 7 + ["ok"] * 3
    assert Variant.objects.get(pk=v.pk).stock == 0
    assert Order.objects.count() == 3


# ---- HTTP layer -------------------------------------------------------------

def test_api_full_flow(make_product):
    v = make_product(prices=(80,), stock=4).variants.get()
    c = APIClient()
    cart_id = c.post("/api/carts/").json()["id"]
    r = c.post(f"/api/carts/{cart_id}/items/", {"variant": v.id, "quantity": 2}, format="json")
    assert r.status_code == 201 and r.json()["items"][0]["quantity"] == 2

    r = c.post(f"/api/carts/{cart_id}/checkout/", {"email": "a@b.com", "payment_token": "tok_ok"}, format="json")
    assert r.status_code == 201
    order = r.json()
    assert order["status"] == "paid" and order["total"] == "160.00"
    assert "id" not in order  # the integer pk is never exposed
    assert c.get(f"/api/orders/{order['public_id']}/").json()["items"][0]["sku"] == v.sku


def test_api_insufficient_stock_returns_409(make_product):
    v = make_product(stock=1).variants.get()
    c = APIClient()
    cart_id = c.post("/api/carts/").json()["id"]
    c.post(f"/api/carts/{cart_id}/items/", {"variant": v.id, "quantity": 5}, format="json")
    r = c.post(f"/api/carts/{cart_id}/checkout/", {"email": "a@b.com", "payment_token": "tok_ok"}, format="json")
    assert r.status_code == 409
    assert r.json()["shortages"][0]["available"] == 1


def test_api_declined_payment_returns_402(make_product):
    v = make_product(stock=3).variants.get()
    c = APIClient()
    cart_id = c.post("/api/carts/").json()["id"]
    c.post(f"/api/carts/{cart_id}/items/", {"variant": v.id, "quantity": 1}, format="json")
    r = c.post(f"/api/carts/{cart_id}/checkout/",
               {"email": "a@b.com", "payment_token": "tok_fail"}, format="json")
    assert r.status_code == 402
    v.refresh_from_db()
    assert v.stock == 3


def test_api_cannot_add_draft_product(make_product):
    v = make_product(status="draft").variants.get()
    c = APIClient()
    cart_id = c.post("/api/carts/").json()["id"]
    r = c.post(f"/api/carts/{cart_id}/items/", {"variant": v.id, "quantity": 1}, format="json")
    assert r.status_code == 400


# ---- found in review -----------------------------------------------------------

def test_orders_cannot_be_read_by_guessing_ids(make_product):
    v = make_product(stock=3).variants.get()
    order = checkout(cart_with((v, 1)).id, "secret@x.com", "tok_ok")
    c = APIClient()
    assert c.get(f"/api/orders/{order.pk}/").status_code == 404           # sequential id
    assert c.get("/api/orders/").status_code in (404, 405)                # no listing
    assert c.get(f"/api/orders/{order.public_id}/").json()["email"] == "secret@x.com"


def test_malformed_cart_id_is_404_not_500():
    c = APIClient()
    for url in ("/api/carts/nope/", "/api/carts/nope/checkout/"):
        r = c.post(url, {"email": "a@b.com", "payment_token": "t"}, format="json") \
            if url.endswith("checkout/") else c.get(url)
        assert r.status_code == 404


def test_product_archived_after_add_cannot_be_bought(make_product):
    v = make_product(stock=3).variants.get()
    cart = cart_with((v, 1))
    v.product.status = "archived"
    v.product.save()
    from orders.services import ProductUnavailable

    with pytest.raises(ProductUnavailable):
        checkout(cart.id, "x@y.com", "tok_ok")
    v.refresh_from_db()
    assert v.stock == 3 and Order.objects.count() == 0

    c = APIClient()
    r = c.post(f"/api/carts/{cart.id}/checkout/", {"email": "a@b.com", "payment_token": "tok_ok"},
               format="json")
    assert r.status_code == 409 and r.json()["unavailable"][0]["variant"] == v.id


def test_items_added_after_the_checkout_snapshot_are_not_deleted(make_product):
    a = make_product(sku="A", stock=3).variants.get()
    b = make_product(sku="B", stock=3).variants.get()
    cart = cart_with((a, 1))

    class AddsItemMidCheckout:
        def charge(self, amount, token):
            CartItem.objects.create(cart=cart, variant=b, quantity=1)  # "other tab"
            from orders.payments import PaymentResult
            return PaymentResult(reference="ref")

    checkout(cart.id, "x@y.com", "tok_ok", gateway=AddsItemMidCheckout())
    assert list(cart.items.values_list("variant_id", flat=True)) == [b.id]


def test_payment_token_is_required(make_product):
    v = make_product(stock=3).variants.get()
    c = APIClient()
    cart_id = c.post("/api/carts/").json()["id"]
    c.post(f"/api/carts/{cart_id}/items/", {"variant": v.id, "quantity": 1}, format="json")
    r = c.post(f"/api/carts/{cart_id}/checkout/", {"email": "a@b.com"}, format="json")
    assert r.status_code == 400 and "payment_token" in r.json()


def test_multi_variant_payment_failure_restores_everything(make_product):
    a = make_product(sku="A", stock=5).variants.get()
    b = make_product(sku="B", stock=5).variants.get()
    cart = cart_with((a, 2), (b, 3))
    with pytest.raises(PaymentFailed):
        checkout(cart.id, "x@y.com", "tok_fail")
    a.refresh_from_db(), b.refresh_from_db()
    assert (a.stock, b.stock) == (5, 5) and cart.items.count() == 2


@pytest.mark.django_db(transaction=True)
def test_opposite_variant_orders_do_not_deadlock(make_product):
    """Carts listing the same variants in opposite order must still all complete."""
    a = make_product(sku="A", stock=50).variants.get()
    b = make_product(sku="B", stock=50).variants.get()
    carts = [cart_with((a, 1), (b, 1)).id if i % 2 else cart_with((b, 1), (a, 1)).id
             for i in range(12)]
    errors, barrier = [], threading.Barrier(len(carts))

    def buy(cid):
        try:
            barrier.wait()
            checkout(cid, "x@y.com", "tok_ok")
        except Exception as exc:  # noqa: BLE001 - any failure is a test failure
            errors.append(repr(exc))
        finally:
            db.connections.close_all()

    threads = [threading.Thread(target=buy, args=(c,)) for c in carts]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert Variant.objects.get(pk=a.pk).stock == 38 and Order.objects.count() == 12


# ---- idempotency key ---------------------------------------------------------------

class CountingGateway:
    def __init__(self):
        self.charges = 0

    def charge(self, amount, token):
        from orders.payments import PaymentResult
        self.charges += 1
        return PaymentResult(reference=f"ref{self.charges}")


def test_retry_with_same_key_returns_same_order_and_charges_once(make_product):
    v = make_product(stock=5).variants.get()
    cart = cart_with((v, 2))
    gw = CountingGateway()
    first = checkout(cart.id, "x@y.com", "tok_ok", gateway=gw, idempotency_key="k-1")
    again = checkout(cart.id, "x@y.com", "tok_ok", gateway=gw, idempotency_key="k-1")
    assert (first.replayed, again.replayed) == (False, True)
    assert first.pk == again.pk and gw.charges == 1 and Order.objects.count() == 1
    v.refresh_from_db()
    assert v.stock == 3  # decremented once


def test_without_key_a_second_checkout_still_fails_as_before(make_product):
    v = make_product(stock=5).variants.get()
    cart = cart_with((v, 1))
    checkout(cart.id, "x@y.com", "tok_ok")
    with pytest.raises(EmptyCart):
        checkout(cart.id, "x@y.com", "tok_ok")


def test_same_key_with_another_cart_is_a_conflict(make_product):
    from orders.services import IdempotencyConflict
    v = make_product(stock=5).variants.get()
    checkout(cart_with((v, 1)).id, "x@y.com", "tok_ok", idempotency_key="k-2")
    with pytest.raises(IdempotencyConflict):
        checkout(cart_with((v, 1)).id, "x@y.com", "tok_ok", idempotency_key="k-2")
    v.refresh_from_db()
    assert v.stock == 4


def test_failed_attempt_can_be_retried_with_the_same_key(make_product):
    v = make_product(stock=5).variants.get()
    cart = cart_with((v, 1))
    with pytest.raises(PaymentFailed):
        checkout(cart.id, "x@y.com", "tok_fail", idempotency_key="k-3")
    order = checkout(cart.id, "x@y.com", "tok_ok", idempotency_key="k-3")
    assert order.status == Order.Status.PAID and Order.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicate_requests_create_one_order(make_product):
    """Double click / client retry racing the original: one order, one charge."""
    v = make_product(stock=5).variants.get()
    cart = cart_with((v, 1))
    gw = CountingGateway()
    results, errors, barrier = [], [], threading.Barrier(6)

    def go():
        try:
            barrier.wait()
            results.append(checkout(cart.id, "x@y.com", "tok_ok", gateway=gw, idempotency_key="dup"))
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))
        finally:
            db.connections.close_all()

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == [] and len({o.pk for o in results}) == 1
    assert sum(not o.replayed for o in results) == 1 and gw.charges == 1
    assert Variant.objects.get(pk=v.pk).stock == 4


def test_api_replay_returns_200_with_the_same_order(make_product):
    v = make_product(prices=(80,), stock=4).variants.get()
    c = APIClient()
    cart_id = c.post("/api/carts/").json()["id"]
    c.post(f"/api/carts/{cart_id}/items/", {"variant": v.id, "quantity": 1}, format="json")
    body = {"email": "a@b.com", "payment_token": "tok_ok"}
    url = f"/api/carts/{cart_id}/checkout/"

    first = c.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="abc-123")
    replay = c.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="abc-123")

    assert first.status_code == 201 and "Idempotent-Replayed" not in first
    assert replay.status_code == 200 and replay["Idempotent-Replayed"] == "true"
    assert replay.json()["public_id"] == first.json()["public_id"]
    assert Order.objects.count() == 1


def test_api_key_reused_with_another_cart_is_409_and_bad_key_is_400(make_product):
    v = make_product(stock=9).variants.get()
    c = APIClient()
    body = {"email": "a@b.com", "payment_token": "tok_ok"}

    def new_cart():
        cid = c.post("/api/carts/").json()["id"]
        c.post(f"/api/carts/{cid}/items/", {"variant": v.id, "quantity": 1}, format="json")
        return cid

    c.post(f"/api/carts/{new_cart()}/checkout/", body, format="json", HTTP_IDEMPOTENCY_KEY="same")
    r = c.post(f"/api/carts/{new_cart()}/checkout/", body, format="json", HTTP_IDEMPOTENCY_KEY="same")
    assert r.status_code == 409
    r = c.post(f"/api/carts/{new_cart()}/checkout/", body, format="json", HTTP_IDEMPOTENCY_KEY="x" * 300)
    assert r.status_code == 400
