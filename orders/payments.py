"""Payment gateway abstraction. `FakePaymentGateway` simulates a provider.

Swap it by pointing settings.PAYMENT_GATEWAY at another class with the same
`charge(amount, token)` signature.
"""
import uuid
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.utils.module_loading import import_string


class PaymentFailed(Exception):
    pass


@dataclass
class PaymentResult:
    reference: str


class FakePaymentGateway:
    """Approves everything except the token `tok_fail` (card declined)."""

    def charge(self, amount: Decimal, token: str) -> PaymentResult:
        if token == "tok_fail":
            raise PaymentFailed("Card declined")
        return PaymentResult(reference=f"fake_{uuid.uuid4().hex[:16]}")


def get_gateway():
    return import_string(settings.PAYMENT_GATEWAY)()
