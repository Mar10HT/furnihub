from django.urls import path

from .views import SalesByDayView, TopProductsView

urlpatterns = [
    path("reports/sales-by-day/", SalesByDayView.as_view(), name="report-sales-by-day"),
    path("reports/top-products/", TopProductsView.as_view(), name="report-top-products"),
]
