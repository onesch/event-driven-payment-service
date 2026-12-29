import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import BaseModel
from standardwebhooks import Webhook, WebhookVerificationError

from src.client_service.security import generate_webhook_secret
from src.webhook_service.exceptions import WebhookDeliveryError
from src.webhook_service.schemas.webhook import WebhookEvent
from src.webhook_service.services import webhook_sender as sender_module
from src.webhook_service.services.destination_guard import DestinationGuard
from src.webhook_service.services.webhook_sender import WebhookSender

WEBHOOK_URL = "https://merchant.example.com/webhooks/payments"
SECRET = generate_webhook_secret()


class SampleData(BaseModel):
    """Any domain payload: the sender must not depend on its shape."""

    order_id: int


@pytest.fixture
def event() -> WebhookEvent[SampleData]:
    return WebhookEvent[SampleData](
        id="order-7-shipped",
        type="order.shipped",
        created_at=datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc),
        data=SampleData(order_id=7),
    )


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
def guard() -> AsyncMock:
    """Destination check stub: every URL is allowed unless a test says otherwise."""
    return AsyncMock(spec=DestinationGuard)


@pytest.fixture
async def make_sender(guard) -> AsyncIterator[Callable[[httpx.MockTransport], WebhookSender]]:
    senders: list[WebhookSender] = []

    def factory(transport: httpx.MockTransport) -> WebhookSender:
        sender = WebhookSender(httpx.AsyncClient(transport=transport), guard=guard)
        senders.append(sender)
        return sender

    yield factory

    for sender in senders:
        await sender.close()


# Test cases for the HTTP request


async def test_send_posts_event_as_json(make_sender, respond_with, requests, event):
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, event, SECRET)

    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == WEBHOOK_URL
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content) == {
        "id": "order-7-shipped",
        "type": "order.shipped",
        "created_at": "2026-11-26T12:00:00Z",
        "data": {"order_id": 7},
    }


# Test cases for the signature, checked the way a receiver does it


async def test_receiver_accepts_the_signature(make_sender, respond_with, requests, event):
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, event, SECRET)

    (request,) = requests
    assert request.headers["webhook-id"] == "order-7-shipped"
    payload = Webhook(SECRET).verify(request.content, dict(request.headers))
    assert payload["data"] == {"order_id": 7}


async def test_receiver_rejects_a_changed_body(make_sender, respond_with, requests, event):
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, event, SECRET)

    (request,) = requests
    forged = request.content.replace(b'"order_id":7', b'"order_id":8')
    assert forged != request.content
    with pytest.raises(WebhookVerificationError):
        Webhook(SECRET).verify(forged, dict(request.headers))


async def test_receiver_rejects_another_clients_secret(
    make_sender, respond_with, requests, event,
):
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, event, generate_webhook_secret())

    (request,) = requests
    with pytest.raises(WebhookVerificationError):
        Webhook(SECRET).verify(request.content, dict(request.headers))


async def test_timestamp_is_the_time_of_the_attempt(make_sender, respond_with, requests, event):
    """An old event is still accepted: the timestamp is not its created_at."""
    event.created_at = datetime.now(timezone.utc) - timedelta(days=1)
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, event, SECRET)

    (request,) = requests
    Webhook(SECRET).verify(request.content, dict(request.headers))


async def test_default_client_configuration():
    sender = WebhookSender()
    client = sender._client

    try:
        assert client.timeout == sender_module.DEFAULT_TIMEOUT
        assert client.follow_redirects is False
        assert client.headers["User-Agent"] == sender_module.USER_AGENT
        assert isinstance(sender._guard, DestinationGuard)
        assert sender._guard.allow_private_urls is False
    finally:
        await sender.close()


# Test cases for the receiver's response


@pytest.mark.parametrize("status_code", [200, 201, 202, 204])
async def test_send_accepts_any_2xx(make_sender, respond_with, event, status_code):
    sender = make_sender(respond_with(status_code))

    await sender.send(WEBHOOK_URL, event, SECRET)


@pytest.mark.parametrize(
    "status_code",
    [500, 502, 503, 504, 408, 425, 429],
)
async def test_send_temporary_error_is_retryable(
    make_sender, respond_with, event, status_code,
):
    sender = make_sender(respond_with(status_code))

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await sender.send(WEBHOOK_URL, event, SECRET)

    assert exc_info.value.retryable is True
    assert exc_info.value.reason == f"HTTP {status_code}"
    assert exc_info.value.url == WEBHOOK_URL


@pytest.mark.parametrize(
    "status_code",
    [301, 302, 400, 401, 403, 404, 410, 422],
)
async def test_send_final_error_is_not_retryable(
    make_sender, respond_with, event, status_code,
):
    """Redirects are not followed and most 4xx will not change on retry."""
    sender = make_sender(respond_with(status_code))

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await sender.send(WEBHOOK_URL, event, SECRET)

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
async def test_send_network_error_is_retryable(make_sender, respond_with, event, error):
    sender = make_sender(respond_with(error=error))

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await sender.send(WEBHOOK_URL, event, SECRET)

    assert exc_info.value.retryable is True
    assert exc_info.value.__cause__ is error
    assert type(error).__name__ in exc_info.value.reason


# Test cases for the client lifecycle


async def test_close_closes_http_client(respond_with):
    client = httpx.AsyncClient(transport=respond_with(200))
    sender = WebhookSender(client)

    await sender.close()

    assert client.is_closed


# Test cases for the destination check


async def test_send_checks_destination_before_request(
    make_sender, respond_with, requests, guard, event,
):
    sender = make_sender(respond_with(200))

    await sender.send(WEBHOOK_URL, event, SECRET)

    guard.check.assert_awaited_once_with(WEBHOOK_URL)
    assert len(requests) == 1


async def test_send_does_not_send_to_refused_destination(
    make_sender, respond_with, requests, guard, event,
):
    error = WebhookDeliveryError(WEBHOOK_URL, "destination is not a public address", retryable=False)
    guard.check.side_effect = error
    sender = make_sender(respond_with(200))

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await sender.send(WEBHOOK_URL, event, SECRET)

    assert exc_info.value is error
    assert requests == []
