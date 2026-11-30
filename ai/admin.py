from django.contrib import admin

from .models import ProductDraft


@admin.register(ProductDraft)
class ProductDraftAdmin(admin.ModelAdmin):
    list_display = ("id", "product", "status", "confidence", "created_at")
    list_filter = ("status", "confidence")
