import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from faststream import AckPolicy
from pydantic import ValidationError

from src.rabbitmq.retry import RETRY_COUNT_HEADER
from src.rabbitmq.routes import EVENT_ROUTES
from src.rabbitmq.topology import build_exchange, build_queue
from src.payment_worker.consumers import payment_consumer as consumer_module
from src.payment_worker.consumers.payment_consumer import (
    PAYMENT_ROUTE,
    get_webhook_secret,
    handle_payment,
    is_retryable,
)
from src.payment_worker.schemas.webhook import build_payment_event
from src.payment_worker.services.payment_processor import PaymentNotFoundError
from src.webhook_service.exceptions import WebhookDeliveryError

MAX_ATTEMPTS = PAYMENT_ROUTE.retry.max_attempts


async def publish_payment_event(broker, message, headers=None) -> None:
    """Publish a message the same way the Outbox publisher does."""
    await broker.publish(
        message,
        exchange=build_exchange(PAYMENT_ROUTE),
        routing_key=PAYMENT_ROUTE.routing_key,
        headers=headers,
    )


# Test cases for the broker topology configured by the consumer


def test_payment_route_uses_configured_event_route():
    assert PAYMENT_ROUTE == EVENT_ROUTES["payment.created"]


def test_consumer_subscribes_using_shared_topology():
    """The consumer must declare exactly what the publisher declares."""
    (subscriber,) = consumer_module.broker.subscribers

    assert subscriber.queue == build_queue(PAYMENT_ROUTE)
    assert subscriber.queue.arguments == build_queue(PAYMENT_ROUTE).arguments
    assert subscriber.exchange == build_exchange(PAYMENT_ROUTE)


def test_consumer_subscribes_to_payment_created_queue():
    (subscriber,) = consumer_module.broker.subscribers

    assert subscriber.queue.name == PAYMENT_ROUTE.queue
    assert subscriber.queue.routing_key == PAYMENT_ROUTE.routing_key
    assert subscriber.queue.durable is True

    assert subscriber.exchange.name == PAYMENT_ROUTE.exchange
    assert subscriber.exchange.durable is True


def test_consumer_rejects_failed_messages():
    """
    Unhandled errors must reject the message without requeue,
    so RabbitMQ dead-letters it to the DLQ instead of redelivering it.
    """
    (subscriber,) = consumer_module.broker.subscribers

    assert subscriber.ack_policy is AckPolicy.REJECT_ON_ERROR


def test_consumer_registers_payment_handler():
    (subscriber,) = consumer_module.broker.subscribers

    assert [handler.name for handler in subscriber.calls] == ["handle_payment"]


# Test cases for handle_payment() called directly


async def test_handle_payment_processes_payment(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
):
    result = await handle_payment(payment_event, raw_payment_message)

    assert result is None
    processor_process.assert_awaited_once_with(
        payment_id=payment_event.payment_id,
    )
    retry_publisher.assert_not_awaited()


async def test_handle_payment_logs_processing(
    payment_event,
    raw_payment_message,
    processor_process,
    caplog,
):
    caplog.set_level(logging.INFO, logger=consumer_module.logger.name)

    await handle_payment(payment_event, raw_payment_message)

    assert (
        f"Received payment event: payment_id={payment_event.payment_id}, "
        f"attempt=1/{MAX_ATTEMPTS}"
    ) in caplog.text
    assert (
        f"Payment processed: payment_id={payment_event.payment_id}, "
        "status=succeeded"
    ) in caplog.text


@pytest.mark.parametrize(
    ("retry_count", "expected_retry"),
    [(0, 1), (MAX_ATTEMPTS - 2, MAX_ATTEMPTS - 1)],
    ids=["first_attempt", "second_to_last_attempt"],
)
async def test_handle_payment_failure_schedules_retry(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    caplog,
    retry_count,
    expected_retry,
):
    """A retried message is acked: the handler must not raise."""
    raw_payment_message.headers = {RETRY_COUNT_HEADER: retry_count}
    processor_process.side_effect = RuntimeError("processing failed")

    await handle_payment(payment_event, raw_payment_message)

    retry_publisher.assert_awaited_once_with(
        consumer_module.broker,
        raw_payment_message,
        PAYMENT_ROUTE,
    )
    assert (
        f"retry {expected_retry} scheduled in "
        f"{PAYMENT_ROUTE.retry.delay_ms(expected_retry)} ms"
    ) in caplog.text
    assert "Payment processed" not in caplog.text


@pytest.mark.parametrize(
    "retry_count",
    [MAX_ATTEMPTS - 1, MAX_ATTEMPTS + 5],
    ids=["last_attempt", "beyond_last_attempt"],
)
async def test_handle_payment_failure_on_last_attempt_propagates(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    caplog,
    retry_count,
):
    """The error must escape the handler so the broker rejects it to the DLQ."""
    raw_payment_message.headers = {RETRY_COUNT_HEADER: retry_count}
    processor_process.side_effect = RuntimeError("processing failed")

    with pytest.raises(RuntimeError, match="processing failed"):
        await handle_payment(payment_event, raw_payment_message)

    retry_publisher.assert_not_awaited()
    assert "moving to DLQ" in caplog.text


async def test_handle_payment_retry_publish_failure_propagates(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
):
    """If the retry cannot be scheduled, the message goes to the DLQ, not lost."""
    processor_process.side_effect = RuntimeError("processing failed")
    retry_publisher.side_effect = ConnectionError("rabbitmq unavailable")

    with pytest.raises(ConnectionError, match="rabbitmq unavailable"):
        await handle_payment(payment_event, raw_payment_message)


# Test cases for the webhook notification


async def test_handle_payment_sends_webhook_with_result(
    payment_event,
    raw_payment_message,
    processor_process,
    processed_payment,
    webhook_send,
    webhook_secret,
):
    """The webhook is signed with the secret of the client that owns the payment."""
    await handle_payment(payment_event, raw_payment_message)

    webhook_secret.assert_awaited_once_with(processed_payment.client_id)
    webhook_send.assert_awaited_once_with(
        url=processed_payment.webhook_url,
        event=build_payment_event(processed_payment),
        secret=webhook_secret.return_value,
    )


async def test_handle_payment_without_secret_sends_nothing(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    webhook_send,
    webhook_secret,
):
    """An unsigned webhook must never be sent; the event is retried instead."""
    webhook_secret.side_effect = ConnectionError("db down")

    await handle_payment(payment_event, raw_payment_message)

    webhook_send.assert_not_awaited()
    retry_publisher.assert_awaited_once()


async def test_get_webhook_secret_reads_it_from_the_client_service(monkeypatch):
    session_maker = MagicMock()
    service_class = MagicMock()
    service_class.return_value.get_webhook_secret = AsyncMock(return_value="whsec_db")
    monkeypatch.setattr(consumer_module, "async_session_maker", session_maker)
    monkeypatch.setattr(consumer_module, "ClientService", service_class)

    assert await get_webhook_secret(7) == "whsec_db"

    session = session_maker.return_value.__aenter__.return_value
    service_class.assert_called_once_with(session)
    service_class.return_value.get_webhook_secret.assert_awaited_once_with(7)


async def test_handle_payment_sends_webhook_after_processing(
    payment_event,
    raw_payment_message,
    processor_process,
    webhook_send,
):
    """The client is told only about a result that is already committed."""
    calls = []
    processor_process.side_effect = (
        lambda **kwargs: calls.append("process") or processor_process.return_value
    )
    webhook_send.side_effect = lambda **kwargs: calls.append("send")

    await handle_payment(payment_event, raw_payment_message)

    assert calls == ["process", "send"]


async def test_handle_payment_processing_error_skips_webhook(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    webhook_send,
):
    processor_process.side_effect = RuntimeError("processing failed")

    await handle_payment(payment_event, raw_payment_message)

    webhook_send.assert_not_awaited()


async def test_handle_payment_retryable_webhook_error_schedules_retry(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    webhook_send,
):
    webhook_send.side_effect = WebhookDeliveryError(
        "https://merchant.example.com", "HTTP 503", retryable=True,
    )

    await handle_payment(payment_event, raw_payment_message)

    retry_publisher.assert_awaited_once_with(
        consumer_module.broker,
        raw_payment_message,
        PAYMENT_ROUTE,
    )


async def test_handle_payment_retryable_webhook_error_on_last_attempt_propagates(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    webhook_send,
    caplog,
):
    raw_payment_message.headers = {RETRY_COUNT_HEADER: MAX_ATTEMPTS - 1}
    webhook_send.side_effect = WebhookDeliveryError(
        "https://merchant.example.com", "HTTP 503", retryable=True,
    )

    with pytest.raises(WebhookDeliveryError):
        await handle_payment(payment_event, raw_payment_message)

    retry_publisher.assert_not_awaited()
    assert f"failed after {MAX_ATTEMPTS} attempts, moving to DLQ" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        WebhookDeliveryError(
            "https://merchant.example.com", "HTTP 404", retryable=False,
        ),
        PaymentNotFoundError("Payment 42 not found"),
    ],
    ids=["webhook_rejected", "payment_not_found"],
)
async def test_handle_payment_permanent_error_goes_to_dlq_without_retry(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    webhook_send,
    caplog,
    error,
):
    """Retrying cannot fix a permanent error, so the first attempt is the last."""
    webhook_send.side_effect = error

    with pytest.raises(type(error)):
        await handle_payment(payment_event, raw_payment_message)

    retry_publisher.assert_not_awaited()
    assert "permanent error, moving to DLQ" in caplog.text


def _consumer_records(caplog, level: int) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.name == consumer_module.logger.name and record.levelno == level
    ]


async def test_handle_payment_webhook_retry_is_logged_without_traceback(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    webhook_send,
    caplog,
):
    """A failed webhook is expected: one warning line, no traceback."""
    webhook_send.side_effect = WebhookDeliveryError(
        "http://127.0.0.1:9000/health", "ConnectError: refused", retryable=True,
    )

    await handle_payment(payment_event, raw_payment_message)

    (record,) = _consumer_records(caplog, logging.WARNING)
    assert not record.exc_info
    assert "retry 1 scheduled" in record.getMessage()
    assert "ConnectError: refused" in record.getMessage()
    assert not _consumer_records(caplog, logging.ERROR)


async def test_handle_payment_unexpected_error_retry_keeps_traceback(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    caplog,
):
    """An unexpected error may be a bug, so its traceback is kept."""
    processor_process.side_effect = RuntimeError("processing failed")

    await handle_payment(payment_event, raw_payment_message)

    (record,) = _consumer_records(caplog, logging.WARNING)
    assert record.exc_info is not None
    assert record.exc_info[0] is RuntimeError


@pytest.mark.parametrize(
    ("headers", "error", "expected_message"),
    [
        (
            {RETRY_COUNT_HEADER: MAX_ATTEMPTS - 1},
            WebhookDeliveryError("u", "HTTP 503", retryable=True),
            "moving to DLQ",
        ),
        (
            {},
            WebhookDeliveryError("u", "HTTP 404", retryable=False),
            "permanent error, moving to DLQ",
        ),
    ],
    ids=["last_attempt", "permanent_error"],
)
async def test_handle_payment_dlq_is_logged_once_without_traceback(
    payment_event,
    raw_payment_message,
    processor_process,
    retry_publisher,
    webhook_send,
    caplog,
    headers,
    error,
    expected_message,
):
    """FastStream logs the re-raised error with its traceback; do not repeat it."""
    raw_payment_message.headers = headers
    webhook_send.side_effect = error

    with pytest.raises(WebhookDeliveryError):
        await handle_payment(payment_event, raw_payment_message)

    (record,) = _consumer_records(caplog, logging.ERROR)
    assert record.exc_info is None
    assert expected_message in record.getMessage()
    assert str(error) in record.getMessage()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RuntimeError("boom"), True),
        (ConnectionError("db down"), True),
        (WebhookDeliveryError("u", "HTTP 503", retryable=True), True),
        (WebhookDeliveryError("u", "HTTP 400", retryable=False), False),
        (PaymentNotFoundError("missing"), False),
    ],
    ids=[
        "unexpected_error",
        "connection_error",
        "webhook_temporary",
        "webhook_permanent",
        "payment_not_found",
    ],
)
def test_is_retryable(error, expected):
    assert is_retryable(error) is expected


# Test cases for messages delivered through the broker


async def test_published_message_is_processed(
    consumer_test_broker,
    payment_message,
    processor_process,
    retry_publisher,
):
    await publish_payment_event(consumer_test_broker, payment_message)

    handle_payment.mock.assert_called_once_with(payment_message)
    processor_process.assert_awaited_once_with(
        payment_id=payment_message["payment_id"],
    )
    retry_publisher.assert_not_awaited()


async def test_published_message_extra_fields_are_ignored(
    consumer_test_broker,
    processor_process,
):
    await publish_payment_event(
        consumer_test_broker,
        {
            "payment_id": 7,
            "event_type": "payment.created",
            "amount": "10.00",
        },
    )

    processor_process.assert_awaited_once_with(payment_id=7)


async def test_published_message_numeric_string_is_coerced(
    consumer_test_broker,
    processor_process,
):
    await publish_payment_event(consumer_test_broker, {"payment_id": "7"})

    processor_process.assert_awaited_once_with(payment_id=7)


@pytest.mark.parametrize(
    "message",
    [
        {},
        {"payment_id": None},
        {"payment_id": 0},
        {"payment_id": -1},
        {"payment_id": "abc"},
        {"event_type": "payment.created"},
    ],
    ids=[
        "missing_payment_id",
        "none_payment_id",
        "zero_payment_id",
        "negative_payment_id",
        "non_numeric_payment_id",
        "unrelated_fields",
    ],
)
async def test_published_invalid_message_is_rejected_without_retry(
    consumer_test_broker,
    processor_process,
    retry_publisher,
    message,
):
    """Invalid messages go straight to the DLQ: retrying cannot fix them."""
    with pytest.raises(ValidationError):
        await publish_payment_event(consumer_test_broker, message)

    processor_process.assert_not_awaited()
    retry_publisher.assert_not_awaited()


async def test_published_message_processing_error_schedules_retry(
    consumer_test_broker,
    payment_message,
    processor_process,
    retry_publisher,
):
    processor_process.side_effect = RuntimeError("processing failed")

    await publish_payment_event(consumer_test_broker, payment_message)

    retry_publisher.assert_awaited_once()

    _, raw_message, route = retry_publisher.await_args.args
    assert raw_message.headers.get(RETRY_COUNT_HEADER) is None
    assert route == PAYMENT_ROUTE


async def test_published_message_processing_error_on_last_attempt_propagates(
    consumer_test_broker,
    payment_message,
    processor_process,
    retry_publisher,
):
    processor_process.side_effect = RuntimeError("processing failed")

    with pytest.raises(RuntimeError, match="processing failed"):
        await publish_payment_event(
            consumer_test_broker,
            payment_message,
            headers={RETRY_COUNT_HEADER: MAX_ATTEMPTS - 1},
        )

    retry_publisher.assert_not_awaited()
