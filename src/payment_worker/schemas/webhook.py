from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel

from src.payment_service.models.payment import Payment, PaymentStatus
from src.webhook_service.schemas.webhook import WebhookEvent


class PaymentWebhookData(BaseModel):
    """Payment state sent in the ``data`` field of a payment webhook."""

    payment_id: int
    status: PaymentStatus
    amount: Decimal
    description: str | None
    created_at: datetime
    processed_at: datetime | None


def build_payment_event(payment: Payment) -> WebhookEvent[PaymentWebhookData]:
    """
    Build the webhook event for a processed payment.

    The event is built only from stored payment fields, so every retry
    sends exactly the same event (same id, same created_at).
    """
    return WebhookEvent[PaymentWebhookData](
        id=f"payment-{payment.id}-{payment.status.value}",
        type=f"payment.{payment.status.value}",
        created_at=payment.processed_at or payment.created_at,
        data=PaymentWebhookData(
            payment_id=payment.id,
            status=payment.status,
            amount=payment.amount,
            description=payment.description,
            created_at=payment.created_at,
            processed_at=payment.processed_at,
        ),
    )
