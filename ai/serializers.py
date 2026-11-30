from rest_framework import serializers

from .models import ProductDraft


class ProductDraftSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source="product.sku", read_only=True)

    class Meta:
        model = ProductDraft
        fields = [
            "id", "product", "product_sku", "status", "source", "description", "category",
            "attributes", "confidence", "issues", "model", "created_at", "reviewed_at",
        ]
        read_only_fields = fields


class CreateDraftSerializer(serializers.Serializer):
    product = serializers.IntegerField()


class ApproveSerializer(serializers.Serializer):
    """The reviewer may fix the AI's text before approving."""

    description = serializers.CharField(required=False)
    category = serializers.CharField(required=False, max_length=80)
    attributes = serializers.DictField(required=False)
