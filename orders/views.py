from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Cart, CartItem, Order
from .serializers import (
    AddItemSerializer,
    CartSerializer,
    CheckoutSerializer,
    OrderSerializer,
)
from .services import EmptyCart, InsufficientStock, PaymentFailed, checkout


class CartViewSet(mixins.CreateModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Anonymous carts identified by an unguessable UUID."""

    queryset = Cart.objects.prefetch_related("items__variant__product")
    serializer_class = CartSerializer

    @action(detail=True, methods=["post"], url_path="items")
    def add_item(self, request, pk=None):
        cart = self.get_object()
        s = AddItemSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        # Setting (not adding) the quantity keeps the call idempotent.
        CartItem.objects.update_or_create(
            cart=cart, variant=s.validated_data["variant"],
            defaults={"quantity": s.validated_data["quantity"]},
        )
        return Response(CartSerializer(self.get_object()).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["delete"], url_path=r"items/(?P<variant_id>\d+)")
    def remove_item(self, request, pk=None, variant_id=None):
        cart = self.get_object()
        get_object_or_404(CartItem, cart=cart, variant_id=variant_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def checkout(self, request, pk=None):
        s = CheckoutSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        get_object_or_404(Cart, pk=pk)
        try:
            order = checkout(pk, s.validated_data["email"], s.validated_data["payment_token"])
        except EmptyCart as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except InsufficientStock as exc:
            return Response(
                {"detail": "Insufficient stock", "shortages": exc.shortages},
                status=status.HTTP_409_CONFLICT,
            )
        except PaymentFailed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_402_PAYMENT_REQUIRED)
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class OrderViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = Order.objects.prefetch_related("items")
    serializer_class = OrderSerializer
