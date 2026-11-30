import django_filters
from django.db.models import Exists, F, OuterRef
from rest_framework.filters import OrderingFilter

from .models import Product, Variant


class ProductFilter(django_filters.FilterSet):
    category = django_filters.CharFilter(field_name="category", lookup_expr="iexact")
    vendor = django_filters.NumberFilter(field_name="vendor_id")
    # Applied together in filter_queryset: a product matches when ONE variant
    # is inside [min_price, max_price] (not "min of one variant, max of another").
    min_price = django_filters.NumberFilter(method="noop")
    max_price = django_filters.NumberFilter(method="noop")

    class Meta:
        model = Product
        fields = ["category", "vendor", "min_price", "max_price"]

    def noop(self, queryset, name, value):
        return queryset

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        low = self.form.cleaned_data.get("min_price")
        high = self.form.cleaned_data.get("max_price")
        if low is None and high is None:
            return queryset
        variants = Variant.objects.filter(product=OuterRef("pk"))
        if low is not None:
            variants = variants.filter(price__gte=low)
        if high is not None:
            variants = variants.filter(price__lte=high)
        return queryset.filter(Exists(variants))


class StableOrderingFilter(OrderingFilter):
    """Ordering with an `id` tiebreaker (stable pagination) and NULL prices last."""

    def filter_queryset(self, request, queryset, view):
        ordering = self.get_ordering(request, queryset, view) or []
        exprs = []
        for field in ordering:
            name = field.lstrip("-")
            if name in ("min_price", "max_price"):
                col = F(name)
                exprs.append(col.desc(nulls_last=True) if field.startswith("-")
                             else col.asc(nulls_last=True))
            else:
                exprs.append(field)
        if not any(isinstance(e, str) and e.lstrip("-") == "id" for e in exprs):
            exprs.append("id")
        return queryset.order_by(*exprs)
