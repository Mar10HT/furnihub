import django_filters

from .models import Product


class ProductFilter(django_filters.FilterSet):
    category = django_filters.CharFilter(field_name="category", lookup_expr="iexact")
    vendor = django_filters.NumberFilter(field_name="vendor_id")
    # min_price / max_price are annotations (see ProductViewSet.get_queryset):
    # a product matches the range when *some* variant falls inside it.
    min_price = django_filters.NumberFilter(field_name="max_price", lookup_expr="gte")
    max_price = django_filters.NumberFilter(field_name="min_price", lookup_expr="lte")

    class Meta:
        model = Product
        fields = ["category", "vendor", "min_price", "max_price"]
