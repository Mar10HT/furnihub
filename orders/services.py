from decimal import Decimal

from django.db import transaction
from django.db.models import F

from catalog.models import Product, Variant

from .models import Cart, Order, OrderItem
from .payments import PaymentFailed, get_gateway


class CheckoutError(Exception):
    pass


class EmptyCart(CheckoutError):
    pass


class IdempotencyConflict(CheckoutError):
    """The same Idempotency-Key was already used for a different cart."""


class ProductUnavailable(CheckoutError):
    def __init__(self, unavailable):
        self.unavailable = unavailable  # [{"variant": id, "reason": "..."}]
        super().__init__("Some items are no longer available")


class InsufficientStock(CheckoutError):
    def __init__(self, shortages):
        self.shortages = shortages  # [{"variant": id, "sku": ..., "requested": n, "available": n}]
        super().__init__("Insufficient stock")


__all__ = ["checkout", "CheckoutError", "EmptyCart", "InsufficientStock",
           "ProductUnavailable", "IdempotencyConflict", "PaymentFailed"]


@transaction.atomic
def checkout(cart_id, email, payment_token, gateway=None, idempotency_key=None):
    """Turn a cart into a paid order, all or nothing.

    1. Lock the cart row, so a double submit of the same cart serialises.
    2. Lock the variant rows (`SELECT ... FOR UPDATE`) in id order. Two
       checkouts competing for the same stock queue up instead of both
       reading the same number, and the fixed order avoids deadlocks.
    3. Verify stock against the *locked* values; raise before touching anything.
    4. Decrement stock, create the order, charge. Any exception (including a
       declined payment) rolls the whole transaction back, stock included.

    Idempotency: with an `idempotency_key`, a retry (timeout, double click) returns the
    order the first request created (`order.replayed = True`) and charges nothing. The
    cart lock makes a concurrent duplicate wait for the first request, then see its
    order. A failed attempt leaves no order behind, so retrying with the same key works.
    """
    cart = Cart.objects.select_for_update().get(pk=cart_id)
    if idempotency_key:
        previous = Order.objects.filter(idempotency_key=idempotency_key).first()
        if previous:
            if previous.cart_id != cart.pk:
                raise IdempotencyConflict("Idempotency-Key was already used with a different cart")
            previous.replayed = True
            return previous
    items = list(cart.items.order_by("variant_id"))
    if not items:
        raise EmptyCart("Cart is empty")

    wanted = {i.variant_id: i.quantity for i in items}
    variants = {
        v.id: v
        for v in Variant.objects.select_for_update(of=("self",))
        .select_related("product")
        .filter(id__in=wanted)
        .order_by("id")
    }

    # A product can be archived (or a variant deleted) after it was added to the cart.
    unavailable = [
        {"variant": vid, "reason": "not found" if vid not in variants else "not for sale"}
        for vid in wanted
        if vid not in variants or variants[vid].product.status != Product.Status.ACTIVE
    ]
    if unavailable:
        raise ProductUnavailable(unavailable)

    shortages = [
        {"variant": vid, "sku": variants[vid].sku, "requested": qty, "available": variants[vid].stock}
        for vid, qty in wanted.items()
        if variants[vid].stock < qty
    ]
    if shortages:
        raise InsufficientStock(shortages)

    order = Order.objects.create(
        email=email, status=Order.Status.PENDING,
        idempotency_key=idempotency_key or None, cart_id=cart.pk,
    )
    total = Decimal("0")
    order_items = []
    for vid, qty in wanted.items():
        v = variants[vid]
        Variant.objects.filter(pk=vid).update(stock=F("stock") - qty)
        order_items.append(
            OrderItem(order=order, variant=v, sku=v.sku, name=v.product.name,
                      unit_price=v.price, quantity=qty)
        )
        total += v.price * qty
    OrderItem.objects.bulk_create(order_items)

    result = (gateway or get_gateway()).charge(total, payment_token)  # may raise PaymentFailed
    order.total = total
    order.payment_reference = result.reference
    order.status = Order.Status.PAID
    order.save(update_fields=["total", "payment_reference", "status"])

    # Only what was charged: an item added from another tab meanwhile stays in the cart.
    cart.items.filter(pk__in=[i.pk for i in items]).delete()
    order.replayed = False
    return order
