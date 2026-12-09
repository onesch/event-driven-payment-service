import logging

import httpx

from src.webhook_service.exceptions import WebhookDeliveryError
from src.webhook_service.schemas.webhook import PaymentWebhookPayload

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
    """

    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client or httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            # A redirect is treated as a failed delivery, not followed:
            # the URL the client registered is the only allowed target.
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )

    async def send(self, url: str, payload: PaymentWebhookPayload) -> None:
        """
        POST the payload to ``url``.

        Returns on any 2xx response, otherwise raises ``WebhookDeliveryError``.
        """
        try:
            response = await self._client.post(
                url,
                content=payload.model_dump_json(),
                headers={
                    "Content-Type": "application/json",
                    "X-Webhook-Id": payload.webhook_id,
                    "X-Webhook-Event": payload.event,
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
                "Webhook delivered: webhook_id=%s, status_code=%s",
                payload.webhook_id,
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
