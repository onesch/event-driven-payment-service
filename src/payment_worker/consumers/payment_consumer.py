import logging
from faststream import AckPolicy
from faststream.rabbit import RabbitBroker, Channel
from faststream.rabbit.annotations import RabbitMessage

from src.settings import (
    RABBITMQ_PREFETCH_COUNT,
    RABBITMQ_URL,
    IS_WEBHOOK_ALLOW_PRIVATE_URLS,
)
from src.payment_worker.schemas.payment import PaymentCreatedEvent
from src.payment_worker.schemas.webhook import build_payment_event
from src.payment_worker.services.payment_processor import (
    PaymentNotFoundError,
    PaymentProcessor,
)
from src.rabbitmq.retry import get_attempt, publish_retry
from src.rabbitmq.routes import EVENT_ROUTES
from src.rabbitmq.topology import build_exchange, build_queue
from src.webhook_service.exceptions import WebhookDeliveryError
from src.webhook_service.services.destination_guard import DestinationGuard
from src.webhook_service.services.webhook_sender import WebhookSender
from src.client_service.services.client import ClientService
from src.database.database import async_session_maker

logger = logging.getLogger(__name__)

PAYMENT_ROUTE = EVENT_ROUTES["payment.created"]

broker = RabbitBroker(
    url=RABBITMQ_URL,
    ack_policy=AckPolicy.REJECT_ON_ERROR,
    default_channel=Channel(prefetch_count=RABBITMQ_PREFETCH_COUNT),
)

webhook_sender = WebhookSender(
    guard=DestinationGuard(allow_private_urls=IS_WEBHOOK_ALLOW_PRIVATE_URLS),
)


def is_retryable(exc: Exception) -> bool:
    """Whether another attempt at the same message could succeed."""
    if isinstance(exc, PaymentNotFoundError):
        return False
    if isinstance(exc, WebhookDeliveryError):
        return exc.retryable
    return True


async def get_webhook_secret(client_id: int) -> str:
    """Load the secret on every attempt, so a rotated one applies to retries too."""
    async with async_session_maker() as session:
        return await ClientService(session).get_webhook_secret(client_id)


@broker.subscriber(
    queue=build_queue(PAYMENT_ROUTE),
    exchange=build_exchange(PAYMENT_ROUTE),
)
async def handle_payment(
    message: PaymentCreatedEvent,
    raw_message: RabbitMessage,
) -> None:
    """
    Consume payment.created events:
    process the payment and notify the client.

    A failed webhook retries the whole message. That is safe because
    processing is idempotent: on a retry the stored result is reused and
    only the webhook is sent again.
    """

    payment_id = message.payment_id
    attempt = get_attempt(raw_message)
    max_attempts = PAYMENT_ROUTE.retry.max_attempts

    logger.info(
        "Received payment event: payment_id=%s, attempt=%s/%s",
        payment_id,
        attempt,
        max_attempts,
    )

    try:
        payment = await PaymentProcessor.process(
            payment_id=payment_id,
        )
        secret = await get_webhook_secret(payment.client_id)
        await webhook_sender.send(
            url=payment.webhook_url,
            event=build_payment_event(payment),
            secret=secret,
        )

    # Errors that end in the DLQ are re-raised and FastStream logs them with
    # the full traceback, so they are logged here only as one short line.
    except Exception as exc:
        if not is_retryable(exc):
            logger.error(
                "Payment event failed with a permanent error, "
                "moving to DLQ: payment_id=%s, error=%s",
                payment_id,
                exc,
            )
            raise

        if attempt >= max_attempts:
            logger.error(
                "Payment processing failed after %s attempts, "
                "moving to DLQ: payment_id=%s, error=%s",
                attempt,
                payment_id,
                exc,
            )
            raise

        retry = await publish_retry(broker, raw_message, PAYMENT_ROUTE)

        # A failed webhook is an expected outcome: one line is enough.
        # Anything else may be a bug, so keep its traceback.
        logger.warning(
            "Payment processing failed, retry %s scheduled in %s ms: "
            "payment_id=%s, attempt=%s/%s, error=%s",
            retry,
            PAYMENT_ROUTE.retry.delay_ms(retry),
            payment_id,
            attempt,
            max_attempts,
            exc,
            exc_info=not isinstance(exc, WebhookDeliveryError),
        )
        return

    logger.info(
        "Payment processed: payment_id=%s, status=%s",
        payment_id,
        payment.status.value,
    )
