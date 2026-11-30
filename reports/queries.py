"""Report queries: one aggregated SQL statement each (GROUP BY in the database)."""
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Sum
from django.db.models.functions import TruncDate

from orders.models import Order, OrderItem

# Pending orders are not revenue yet.
REVENUE_STATUSES = (Order.Status.PAID, Order.Status.SHIPPED)


def sales_by_day(date_from=None, date_to=None):
    qs = Order.objects.filter(status__in=REVENUE_STATUSES)
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)
    return list(
        qs.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(orders=Count("id"), revenue=Sum("total"))
        .order_by("day")
    )


def top_products(limit=10, date_from=None, date_to=None):
    qs = OrderItem.objects.filter(order__status__in=REVENUE_STATUSES)
    if date_from:
        qs = qs.filter(order__created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(order__created_at__date__lte=date_to)
    line_total = ExpressionWrapper(
        F("quantity") * F("unit_price"), output_field=DecimalField(max_digits=14, decimal_places=2)
    )
    return list(
        qs.values(
            product_id=F("variant__product_id"),
            product_sku=F("variant__product__sku"),
            product_name=F("variant__product__name"),
        )
        .annotate(units=Sum("quantity"), revenue=Sum(line_total))
        .order_by("-units", "-revenue", "product_id")[:limit]
    )
