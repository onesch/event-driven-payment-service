import logging

import httpx

from src.webhook_service.exceptions import WebhookDeliveryError
from src.webhook_service.schemas.webhook import WebhookEvent
from src.webhook_service.services.destination_guard import DestinationGuard

logger = logging.getLogger(__name__)

# The receiver must answer quickly and do its own work asynchronously.
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=3.0)
USER_AGENT = "payment-service-webhooks/1.0"

# 4xx responses that may succeed later; any other 4xx is final.
RETRYABLE_CLIENT_ERRORS = frozenset({408, 425, 429})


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

    async def send(self, url: str, event: WebhookEvent) -> None:
        """
        POST the event to ``url`` as JSON.

        Returns on any 2xx response, otherwise raises ``WebhookDeliveryError``.
        """
        await self._guard.check(url)

        try:
            response = await self._client.post(
                url,
                content=event.model_dump_json(),
                # Id and type are duplicated in headers so the receiver can
                # dedupe and route without parsing the body.
                headers={
                    "Content-Type": "application/json",
                    "X-Webhook-Id": event.id,
                    "X-Webhook-Event": event.type,
                },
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
