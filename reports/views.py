from rest_framework import serializers
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from . import queries


class RangeSerializer(serializers.Serializer):
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=100, default=10)

    def validate(self, attrs):
        for key in ("date_from", "date_to"):
            if attrs.get(key) and not 1970 <= attrs[key].year <= 9998:
                raise serializers.ValidationError({key: "year must be between 1970 and 9998"})
        if attrs.get("date_from") and attrs.get("date_to") and attrs["date_from"] > attrs["date_to"]:
            raise serializers.ValidationError("`from` must not be after `to`")
        return attrs


def _money(rows):
    """Money goes out as strings, never floats."""
    return [{**r, "revenue": f"{r['revenue']:.2f}"} for r in rows]


def _params(request):
    s = RangeSerializer(data={k: v for k, v in {
        "date_from": request.query_params.get("from"),
        "date_to": request.query_params.get("to"),
        "limit": request.query_params.get("limit"),
    }.items() if v})
    s.is_valid(raise_exception=True)
    return s.validated_data


class SalesByDayView(APIView):
    """GET /api/reports/sales-by-day/?from=YYYY-MM-DD&to=YYYY-MM-DD"""

    permission_classes = [IsAdminUser]

    def get(self, request):
        p = _params(request)
        return Response(_money(queries.sales_by_day(p.get("date_from"), p.get("date_to"))))


class TopProductsView(APIView):
    """GET /api/reports/top-products/?limit=10&from=...&to=..."""

    permission_classes = [IsAdminUser]

    def get(self, request):
        p = _params(request)
        return Response(_money(queries.top_products(p["limit"], p.get("date_from"), p.get("date_to"))))
