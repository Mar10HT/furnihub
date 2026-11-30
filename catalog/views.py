from django.db.models import Case, Max, Min, Sum, Value, When, BooleanField
from django.db.models.functions import Coalesce
from rest_framework import viewsets

from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter

from .filters import ProductFilter, StableOrderingFilter
from .models import Product, Vendor
from .serializers import (
    ProductDetailSerializer,
    ProductListSerializer,
    VendorSerializer,
)


class VendorViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Vendor.objects.order_by("name")
    serializer_class = VendorSerializer
    pagination_class = None


class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    """Public catalog: only `active` products are exposed.

    Filters: ?category= ?vendor=<id> ?min_price= ?max_price=
    Search:  ?search= (name, sku, description)
    Order:   ?ordering=name|-name|min_price|-min_price
    """

    filterset_class = ProductFilter
    filter_backends = [DjangoFilterBackend, SearchFilter, StableOrderingFilter]
    search_fields = ["name", "sku", "description"]
    ordering_fields = ["name", "min_price", "created_at"]
    ordering = ["id"]

    def get_queryset(self):
        qs = (
            Product.objects.filter(status=Product.Status.ACTIVE)
            .select_related("vendor")
            .annotate(
                min_price=Min("variants__price"),
                max_price=Max("variants__price"),
                total_stock=Coalesce(Sum("variants__stock"), 0),
            )
            .annotate(
                in_stock=Case(
                    When(total_stock__gt=0, then=Value(True)),
                    default=Value(False),
                    output_field=BooleanField(),
                )
            )
        )
        if self.action == "retrieve":
            qs = qs.prefetch_related("variants")
        return qs

    def get_serializer_class(self):
        if self.action == "retrieve":
            return ProductDetailSerializer
        return ProductListSerializer
