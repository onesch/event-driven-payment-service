import json
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from src.payment_service.models.payment import PaymentStatus
from src.webhook_service.exceptions import WebhookDeliveryError
from src.webhook_service.schemas.webhook import PaymentWebhookPayload
from src.webhook_service.services import webhook_sender as sender_module
from src.webhook_service.services.webhook_sender import WebhookSender
from tests.fixtures.payment_worker import make_payment

WEBHOOK_URL = "https://merchant.example.com/webhooks/payments"


@pytest.fixture
def payload() -> PaymentWebhookPayload:
    return PaymentWebhookPayload.from_payment(make_payment(PaymentStatus.SUCCEEDED))


@pytest.fixture
def requests() -> list[httpx.Request]:
    """Requests that reached the mocked receiver."""
    return []


@pytest.fixture
def respond_with(requests) -> Callable[..., httpx.MockTransport]:
    def factory(status_code: int = 200, error: Exception | None = None):
        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if error is not None:
                raise error
            return httpx.Response(status_code)

        return httpx.MockTransport(handler)

    return factory


@pytest.fixture
async def make_sender() -> AsyncIterator[Callable[[httpx.MockTransport], WebhookSender]]:
    senders: list[WebhookSender] = []

    def factory(transport: httpx.MockTransport) -> WebhookSender:
        sender = WebhookSender(httpx.AsyncClient(transport=transport))
        senders.append(sender)
        return sender

    yield factory

    for sender in senders:
        await sender.close()


# Test cases for the payload


def test_payload_from_payment():
    payment = make_payment(PaymentStatus.FAILED, payment_id=7)

    payload = PaymentWebhookPayload.from_payment(payment)

    assert payload.event == "payment.failed"
    assert payload.payment_id == 7
    assert payload.status is PaymentStatus.FAILED
    assert payload.amount == payment.amount
    assert payload.processed_at == payment.processed_at
    assert payload.webhook_id == "payment-7-failed"


def test_payload_serializes_amount_as_exact_string(payload):
    body = json.loads(payload.model_dump_json())

    assert body["amount"] == "100.00"
    assert body["status"] == "succeeded"
    assert body["created_at"] == "2026-11-26T12:00:00Z"


# Test cases for the HTTP request


async def test_send_posts_json_payload(make_sender, respond_with, requests, payload):
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, payload)

    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == WEBHOOK_URL
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content) == json.loads(payload.model_dump_json())


async def test_send_sets_webhook_headers(make_sender, respond_with, requests, payload):
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, payload)

    (request,) = requests
    assert request.headers["X-Webhook-Id"] == "payment-42-succeeded"
    assert request.headers["X-Webhook-Event"] == "payment.succeeded"


async def test_default_client_configuration():
    sender = WebhookSender()
    client = sender._client

    try:
        assert client.timeout == sender_module.DEFAULT_TIMEOUT
        assert client.follow_redirects is False
        assert client.headers["User-Agent"] == sender_module.USER_AGENT
    finally:
        await sender.close()


# Test cases for the receiver's response


@pytest.mark.parametrize("status_code", [200, 201, 202, 204])
async def test_send_accepts_any_2xx(make_sender, respond_with, payload, status_code):
    sender = make_sender(respond_with(status_code))

    await sender.send(WEBHOOK_URL, payload)


@pytest.mark.parametrize(
    "status_code",
    [500, 502, 503, 504, 408, 425, 429],
)
async def test_send_temporary_error_is_retryable(
    make_sender, respond_with, payload, status_code,
):
    sender = make_sender(respond_with(status_code))

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await sender.send(WEBHOOK_URL, payload)

    assert exc_info.value.retryable is True
    assert exc_info.value.reason == f"HTTP {status_code}"
    assert exc_info.value.url == WEBHOOK_URL


@pytest.mark.parametrize(
    "status_code",
    [301, 302, 400, 401, 403, 404, 410, 422],
)
async def test_send_final_error_is_not_retryable(
    make_sender, respond_with, payload, status_code,
):
    """Redirects are not followed and most 4xx will not change on retry."""
    sender = make_sender(respond_with(status_code))

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await sender.send(WEBHOOK_URL, payload)

    assert exc_info.value.retryable is False


# Test cases for network errors


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("connection refused"),
        httpx.ConnectTimeout("connect timed out"),
        httpx.ReadTimeout("read timed out"),
        httpx.RemoteProtocolError("server disconnected"),
    ],
    ids=["connect_error", "connect_timeout", "read_timeout", "disconnected"],
)
async def test_send_network_error_is_retryable(make_sender, respond_with, payload, error):
    sender = make_sender(respond_with(error=error))

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await sender.send(WEBHOOK_URL, payload)

    assert exc_info.value.retryable is True
    assert exc_info.value.__cause__ is error
    assert type(error).__name__ in exc_info.value.reason


# Test cases for the client lifecycle


async def test_close_closes_http_client(respond_with):
    client = httpx.AsyncClient(transport=respond_with(200))
    sender = WebhookSender(client)

    await sender.close()

    assert client.is_closed
