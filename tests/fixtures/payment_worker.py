import pytest
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, Mock, create_autospec
from faststream.rabbit import RabbitBroker, TestRabbitBroker
from faststream.rabbit.message import RabbitMessage

from src.payment_service.models.payment import Payment, PaymentStatus
from src.payment_worker.consumers import payment_consumer as consumer_module
from src.payment_worker.schemas.payment import PaymentCreatedEvent
from src.payment_worker.services import payment_processor as processor_module
from src.rabbitmq.retry import get_retry_count


@pytest.fixture
def payment_message() -> dict:
    """``payment.created`` message body consumed by the payment worker."""
    return {"payment_id": 42}


@pytest.fixture
def payment_event(payment_message) -> PaymentCreatedEvent:
    """Validated ``payment.created`` event passed to the handler."""
    return PaymentCreatedEvent(**payment_message)


def make_payment(
    status: PaymentStatus = PaymentStatus.PENDING,
    payment_id: int = 42,
) -> Payment:
    """Detached ``Payment`` as the processor loads it from the database."""
    processed = status != PaymentStatus.PENDING

    return Payment(
        id=payment_id,
        client_id=7,
        idempotency_key="test-idempotency-key",
        amount=Decimal("100.00"),
        description="Test payment",
        status=status,
        webhook_url="https://merchant.example.com/webhooks/payments",
        created_at=datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc),
        processed_at=(
            datetime(2026, 11, 26, 12, 0, 3, tzinfo=timezone.utc)
            if processed
            else None
        ),
    )


@pytest.fixture
def pending_payment() -> Payment:
    return make_payment(PaymentStatus.PENDING)


@pytest.fixture
def processed_payment() -> Payment:
    return make_payment(PaymentStatus.SUCCEEDED)


@pytest.fixture
def processor_session_maker(
    monkeypatch,
    pending_payment,
    processed_payment,
) -> Mock:
    """
    Mock the global async SQLAlchemy session factory used by the processor.

    Every ``async with`` block gets the same session. By default it loads
    a pending payment and the UPDATE returns it with a final status.
    """
    session = AsyncMock()
    session.__aenter__.return_value = session
    # Do not suppress exceptions raised inside the ``async with`` block.
    session.__aexit__.return_value = False

    session.get.return_value = pending_payment
    session.execute.return_value = Mock(
        scalar_one_or_none=Mock(return_value=processed_payment),
    )

    maker = Mock(return_value=session)
    monkeypatch.setattr(
        processor_module,
        "async_session_maker",
        maker,
    )

    return maker


@pytest.fixture
def processor_session(processor_session_maker) -> AsyncMock:
    """Session yielded by the mocked session factory."""
    return processor_session_maker.return_value


@pytest.fixture
def processor_sleep(monkeypatch) -> AsyncMock:
    """Mock the simulated processing delay so tests do not wait for real time."""
    sleep = AsyncMock()
    monkeypatch.setattr(processor_module.asyncio, "sleep", sleep)
    return sleep


@pytest.fixture
def processing_delay(monkeypatch) -> Mock:
    """Mock the simulated processing duration."""
    uniform = Mock(return_value=3.0)
    monkeypatch.setattr(processor_module.random, "uniform", uniform)
    return uniform


@pytest.fixture
def payment_outcome(monkeypatch) -> Mock:
    """Mock the simulated payment result roll (values below 0.9 succeed)."""
    roll = Mock(return_value=0.0)
    monkeypatch.setattr(processor_module.random, "random", roll)
    return roll


@pytest.fixture
def processor_process(monkeypatch, processed_payment) -> AsyncMock:
    """Mock ``PaymentProcessor.process`` used by the consumer handler."""
    process = AsyncMock(return_value=processed_payment)

    monkeypatch.setattr(
        consumer_module,
        "PaymentProcessor",
        Mock(process=process),
    )

    return process


@pytest.fixture
def webhook_send(monkeypatch) -> AsyncMock:
    """
    Mock ``WebhookSender.send`` of the sender shared by the consumer.

    Autospec keeps the real signature: a call with a missing or unknown
    argument fails here just as it would in production.
    """
    send = create_autospec(consumer_module.webhook_sender.send)
    monkeypatch.setattr(consumer_module.webhook_sender, "send", send)
    return send


@pytest.fixture
def webhook_secret(monkeypatch) -> AsyncMock:
    """Mock ``get_webhook_secret`` so the consumer does not read the database."""
    get_secret = AsyncMock(return_value="whsec_test")
    monkeypatch.setattr(consumer_module, "get_webhook_secret", get_secret)
    return get_secret


@pytest.fixture
def raw_payment_message() -> Mock:
    """
    Consumed RabbitMQ message passed to the handler alongside the event.

    Defaults to the first delivery (no ``x-retry-count`` header).
    """
    message = Mock(spec=RabbitMessage)
    message.headers = {}
    return message


@pytest.fixture
def retry_publisher(monkeypatch) -> AsyncMock:
    """Mock ``publish_retry`` used by the consumer handler."""
    publish_retry = AsyncMock(
        side_effect=lambda broker, message, route: get_retry_count(message) + 1
    )
    monkeypatch.setattr(consumer_module, "publish_retry", publish_retry)
    return publish_retry


@pytest.fixture
async def consumer_test_broker() -> AsyncIterator[RabbitBroker]:
    """
    In-memory FastStream broker for the payment consumer.

    Messages go through the real subscriber pipeline (decoding and
    pydantic validation) without a running RabbitMQ.
    """
    async with TestRabbitBroker(consumer_module.broker) as broker:
        yield broker
