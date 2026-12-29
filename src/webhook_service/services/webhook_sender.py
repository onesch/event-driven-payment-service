import logging
from datetime import datetime, timezone
import httpx
from standardwebhooks import Webhook

from src.webhook_service.exceptions import WebhookDeliveryError
from src.webhook_service.schemas.webhook import WebhookEvent
from src.webhook_service.services.destination_guard import DestinationGuard

logger = logging.getLogger(__name__)

# The receiver must answer quickly and do its own work asynchronously.
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=3.0)
USER_AGENT = "payment-service-webhooks/1.0"

# 4xx responses that may succeed later; any other 4xx is final.
RETRYABLE_CLIENT_ERRORS = frozenset({408, 425, 429})


def build_headers(event_id: str, body: bytes, secret: str) -> dict[str, str]:
    """
    Headers of a signed webhook (https://www.standardwebhooks.com).

    The timestamp is the time of this attempt, not of the event: receivers
    reject old timestamps, so a late retry must carry a fresh one.
    """
    timestamp = datetime.now(timezone.utc)
    return {
        "Content-Type": "application/json",
        "webhook-id": event_id,
        "webhook-timestamp": str(int(timestamp.timestamp())),
        "webhook-signature": Webhook(secret).sign(event_id, timestamp, body),
    }


class WebhookSender:
    """
    Delivers webhook notifications over HTTP.

    One instance (and its connection pool) is shared by the whole worker;
    call ``close()`` on shutdown (see payment_worker.main).

    Every URL is checked by ``guard`` before sending; by default only public
    addresses are allowed (see DestinationGuard).
    """

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        guard: DestinationGuard | None = None,
    ):
        self._guard = guard or DestinationGuard()
        self._client = client or httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            # A redirect is treated as a failed delivery, not followed:
            # the URL the client registered is the only allowed target.
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )

    async def send(self, url: str, event: WebhookEvent, secret: str) -> None:
        """
        POST the event to ``url`` as JSON, signed with the client's ``secret``.

        Returns on any 2xx response, otherwise raises ``WebhookDeliveryError``.
        """
        await self._guard.check(url)

        # Serialized once: the signature covers exactly the bytes that are sent.
        body = event.model_dump_json().encode()

        try:
            response = await self._client.post(
                url=url,
                content=body,
                headers=build_headers(event.id, body, secret),
            )
        except httpx.TransportError as exc:
            # Connection refused, DNS failure, timeout, broken connection.
            raise WebhookDeliveryError(
                url,
                f"{type(exc).__name__}: {exc}",
                retryable=True,
            ) from exc

        if response.is_success:
            logger.info(
                "Webhook delivered: id=%s, type=%s, status_code=%s",
                event.id,
                event.type,
                response.status_code,
            )
            return

        status_code = response.status_code
        raise WebhookDeliveryError(
            url,
            f"HTTP {status_code}",
            retryable=status_code >= 500 or status_code in RETRYABLE_CLIENT_ERRORS,
        )

    async def close(self) -> None:
        await self._client.aclose()
