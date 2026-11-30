from django.db import IntegrityError, transaction
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from .models import Cart, CartItem, Order
from .serializers import (
    AddItemSerializer,
    CartSerializer,
    CheckoutSerializer,
    OrderSerializer,
)
from .services import (
    EmptyCart,
    IdempotencyConflict,
    InsufficientStock,
    PaymentFailed,
    ProductUnavailable,
    checkout,
)


class CartViewSet(mixins.CreateModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Anonymous carts identified by an unguessable UUID."""

    queryset = Cart.objects.prefetch_related("items__variant__product")
    serializer_class = CartSerializer
    throttle_scope = None  # per-action override on `checkout` (see config.settings rates)

    @action(detail=True, methods=["post"], url_path="items")
    def add_item(self, request, pk=None):
        cart = self.get_object()
        s = AddItemSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        # Setting (not adding) the quantity keeps the call idempotent.
        for _ in range(2):  # a parallel identical request can win the insert race
            try:
                with transaction.atomic():
                    CartItem.objects.update_or_create(
                        cart=cart, variant=s.validated_data["variant"],
                        defaults={"quantity": s.validated_data["quantity"]},
                    )
                break
            except IntegrityError:
                continue
        return Response(CartSerializer(self.get_object()).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["delete"], url_path=r"items/(?P<variant_id>\d+)")
    def remove_item(self, request, pk=None, variant_id=None):
        cart = self.get_object()
        get_object_or_404(CartItem, cart=cart, variant_id=variant_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"], throttle_scope="checkout")
    def checkout(self, request, pk=None):
        s = CheckoutSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        cart = self.get_object()  # 404 for unknown or malformed ids
        key = request.headers.get("Idempotency-Key")
        if key is not None and not 1 <= len(key) <= 255:
            return Response({"detail": "Idempotency-Key must be 1-255 characters"},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            order = checkout(cart.pk, s.validated_data["email"], s.validated_data["payment_token"],
                             idempotency_key=key)
        except (IdempotencyConflict, IntegrityError) as exc:  # IntegrityError: parallel use of one key
            detail = str(exc) if isinstance(exc, IdempotencyConflict) else "Idempotency-Key is already in use"
            return Response({"detail": detail}, status=status.HTTP_409_CONFLICT)
        except EmptyCart as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ProductUnavailable as exc:
            return Response(
                {"detail": str(exc), "unavailable": exc.unavailable},
                status=status.HTTP_409_CONFLICT,
            )
        except InsufficientStock as exc:
            return Response(
                {"detail": "Insufficient stock", "shortages": exc.shortages},
                status=status.HTTP_409_CONFLICT,
            )
        except PaymentFailed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_402_PAYMENT_REQUIRED)
        data = OrderSerializer(order).data
        if order.replayed:  # same request seen before: same answer, nothing charged again
            return Response(data, status=status.HTTP_200_OK, headers={"Idempotent-Replayed": "true"})
        return Response(data, status=status.HTTP_201_CREATED)


class OrderViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Looked up by the unguessable `public_id` returned at checkout (no listing)."""

    queryset = Order.objects.prefetch_related("items")
    serializer_class = OrderSerializer
    lookup_field = "public_id"
