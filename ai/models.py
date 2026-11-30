from django.conf import settings
from django.db import models

from catalog.models import Product


class ProductDraft(models.Model):
    """AI-suggested cleanup of a product. Never applied until a human approves it."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="drafts")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    source = models.JSONField(help_text="Snapshot of the dirty data that was sent to the model")
    description = models.TextField()
    category = models.CharField(max_length=80)
    attributes = models.JSONField(default=dict)
    confidence = models.CharField(max_length=10, blank=True)
    issues = models.JSONField(default=list, help_text="Things the model could not verify")
    model = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "-created_at"], name="draft_status_created_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["product"], condition=models.Q(status="pending"),
                name="uniq_pending_draft_per_product",
            )
        ]
        ordering = ["-id"]
