from django.contrib import admin

from .models import Product, Variant, Vendor


@admin.register(Vendor)
class VendorAdmin(admin.ModelAdmin):
    list_display = ("name", "file_format")


class VariantInline(admin.TabularInline):
    model = Variant
    extra = 0


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "category", "vendor", "status")
    list_filter = ("status", "category", "vendor")
    search_fields = ("sku", "name")
    list_select_related = ("vendor",)
    inlines = [VariantInline]
