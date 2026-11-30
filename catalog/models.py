from django.db import models
from django.db.models import Q


class Vendor(models.Model):
    class FileFormat(models.TextChoices):
        CSV = "csv", "CSV (comma separated)"
        TSV = "tsv", "TSV (tab separated)"
        JSON = "json", "JSON (array of objects)"

    name = models.CharField(max_length=120, unique=True)
    file_format = models.CharField(
        max_length=8, choices=FileFormat.choices, default=FileFormat.CSV
    )

    def __str__(self):
        return self.name


class Product(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    sku = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=80, blank=True)
    vendor = models.ForeignKey(Vendor, on_delete=models.PROTECT, related_name="products")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    # Normalised attributes (material, style...). Filled by the AI approval flow.
    attributes = models.JSONField(default=dict, blank=True)
    # Set when a human approves AI-cleaned content: vendor re-imports then leave
    # name/description/category alone and only refresh variants (price, stock).
    content_locked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # The vendor's SKU is the natural key used by the importer to upsert.
            models.UniqueConstraint(fields=["vendor", "sku"], name="uniq_product_vendor_sku"),
        ]
        indexes = [
            # Public listing: active products filtered by category / vendor.
            models.Index(fields=["status", "category"], name="product_status_category_idx"),
            models.Index(fields=["vendor", "status"], name="product_vendor_status_idx"),
            models.Index(fields=["name"], name="product_name_idx"),
        ]
        ordering = ["id"]

    def __str__(self):
        return f"{self.sku} - {self.name}"


class Variant(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    sku = models.CharField(max_length=64)
    color = models.CharField(max_length=60, blank=True)
    size = models.CharField(max_length=60, blank=True)  # measure, e.g. "180x90 cm"
    price = models.DecimalField(max_digits=10, decimal_places=2)
    stock = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product", "sku"], name="uniq_variant_product_sku"),
            models.CheckConstraint(condition=Q(price__gte=0), name="variant_price_gte_0"),
        ]
        indexes = [
            models.Index(fields=["price"], name="variant_price_idx"),
        ]
        ordering = ["id"]

    def __str__(self):
        return f"{self.product.sku}/{self.sku}"
