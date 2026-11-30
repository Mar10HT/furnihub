from django.db import IntegrityError, transaction
from rest_framework.generics import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from catalog.models import Product

from .models import ProductDraft
from .serializers import ApproveSerializer, CreateDraftSerializer, ProductDraftSerializer
from .services import AIError, AIUnavailable, generate_draft


class ProductDraftViewSet(
    mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Staff-only. POST {product: id} asks Claude for a cleanup draft; a human then
    approves (optionally editing it) or rejects it."""

    permission_classes = [IsAdminUser]
    serializer_class = ProductDraftSerializer
    filterset_fields = ["status", "product"]
    queryset = ProductDraft.objects.select_related("product")

    def create(self, request, *args, **kwargs):
        s = CreateDraftSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        product = get_object_or_404(
            Product.objects.select_related("vendor").prefetch_related("variants"),
            pk=s.validated_data["product"],
        )
        if ProductDraft.objects.filter(product=product, status=ProductDraft.Status.PENDING).exists():
            return Response(
                {"detail": "This product already has a pending draft; review it first"},
                status=status.HTTP_409_CONFLICT,
            )
        try:
            draft = generate_draft(product)
        except IntegrityError:  # a parallel request created the pending draft first
            return Response({"detail": "This product already has a pending draft; review it first"},
                            status=status.HTTP_409_CONFLICT)
        except AIUnavailable as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except AIError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(ProductDraftSerializer(draft).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        edits = ApproveSerializer(data=request.data)
        edits.is_valid(raise_exception=True)
        with transaction.atomic():
            draft = get_object_or_404(ProductDraft.objects.select_for_update(of=("self",)), pk=pk)
            product = get_object_or_404(Product.objects.select_for_update(), pk=draft.product_id)
            if draft.status != ProductDraft.Status.PENDING:
                return Response({"detail": f"Draft is already {draft.status}"},
                                status=status.HTTP_409_CONFLICT)
            # The draft was made from a snapshot; don't overwrite edits made since.
            current = {k: getattr(product, k) for k in ("name", "description", "category")}
            if current != {k: draft.source[k] for k in current}:
                return Response(
                    {"detail": "The product changed after this draft was generated; "
                               "reject it and generate a new one"},
                    status=status.HTTP_409_CONFLICT,
                )
            for field, value in edits.validated_data.items():
                setattr(draft, field, value)
            product.description = draft.description
            product.category = draft.category
            product.attributes = draft.attributes
            product.content_locked = True  # vendor re-imports must not undo the review
            product.save(update_fields=[
                "description", "category", "attributes", "content_locked", "updated_at"])
            draft.status = ProductDraft.Status.APPROVED
            draft.reviewed_by, draft.reviewed_at = request.user, timezone.now()
            draft.save()
        return Response(ProductDraftSerializer(draft).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        with transaction.atomic():
            draft = get_object_or_404(ProductDraft.objects.select_for_update(), pk=pk)
            if draft.status != ProductDraft.Status.PENDING:
                return Response({"detail": f"Draft is already {draft.status}"},
                                status=status.HTTP_409_CONFLICT)
            draft.status = ProductDraft.Status.REJECTED
            draft.reviewed_by, draft.reviewed_at = request.user, timezone.now()
            draft.save()
        return Response(ProductDraftSerializer(draft).data)
