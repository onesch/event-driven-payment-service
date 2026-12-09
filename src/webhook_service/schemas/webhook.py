from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel

from src.payment_service.models.payment import Payment, PaymentStatus


class PaymentWebhookPayload(BaseModel):
    """Body of the notification sent to the payment's ``webhook_url``."""

    event: str
    payment_id: int
    status: PaymentStatus
    amount: Decimal
    description: str | None
    created_at: datetime
    processed_at: datetime | None

    @classmethod
    def from_payment(cls, payment: Payment) -> "PaymentWebhookPayload":
        return cls(
            event=f"payment.{payment.status.value}",
            payment_id=payment.id,
            status=payment.status,
            amount=payment.amount,
            description=payment.description,
            created_at=payment.created_at,
            processed_at=payment.processed_at,
        )

    @property
    def webhook_id(self) -> str:
        """
        Stable identifier of this notification.

        It is the same on every delivery attempt, so the receiver can use it
        to drop duplicates (delivery is at-least-once).
        """
        return f"payment-{self.payment_id}-{self.status.value}"
