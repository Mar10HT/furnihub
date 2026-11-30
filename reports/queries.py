"""Report queries: one aggregated SQL statement each (GROUP BY in the database)."""
import datetime

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from orders.models import Order, OrderItem

# Pending orders are not revenue yet.
REVENUE_STATUSES = (Order.Status.PAID, Order.Status.SHIPPED)


def _bounds(qs, field, date_from, date_to):
    """[from 00:00, to+1 00:00) so the (status, created_at) index can be used."""
    day = datetime.timedelta(days=1)
    if date_from:
        qs = qs.filter(**{f"{field}__gte": _start(date_from)})
    if date_to:
        qs = qs.filter(**{f"{field}__lt": _start(date_to + day)})
    return qs


def _start(d):
    return timezone.make_aware(datetime.datetime.combine(d, datetime.time.min))


def sales_by_day(date_from=None, date_to=None):
    qs = Order.objects.filter(status__in=REVENUE_STATUSES)
    qs = _bounds(qs, "created_at", date_from, date_to)
    return list(
        qs.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(orders=Count("id"), revenue=Sum("total"))
        .order_by("day")
    )


def top_products(limit=10, date_from=None, date_to=None):
    qs = OrderItem.objects.filter(order__status__in=REVENUE_STATUSES)
    qs = _bounds(qs, "order__created_at", date_from, date_to)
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
