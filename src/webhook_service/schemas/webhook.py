from datetime import datetime

from pydantic import BaseModel


class WebhookEvent[DataT: BaseModel](BaseModel):
    """
    Envelope of every webhook notification, whatever its domain.

    The sender only relies on this envelope; the domain that emits the event
    defines ``data`` and builds the event (see payment_worker.schemas.webhook).
    """

    # Stable identifier of the event: the same on every delivery attempt,
    # so the receiver can use it to drop duplicates (delivery is at-least-once).
    id: str
    # Event type, e.g. "payment.succeeded"; the receiver routes on it.
    type: str
    # When the event happened, not when it was sent: it must not change
    # between retries of the same event.
    created_at: datetime
    data: DataT
