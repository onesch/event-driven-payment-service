import pytest
from unittest.mock import AsyncMock
from fastapi import status as http_status
from httpx import AsyncClient


PAYMENT_REQUESTS = [
    pytest.param("GET", "/api/v1/payments/1", id="get_payment"),
    pytest.param("POST", "/api/v1/payments/", id="create_payment"),
]


def assert_unauthorized(response) -> None:
    assert response.status_code == http_status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Invalid or missing API key"}
    assert response.headers["WWW-Authenticate"] == "APIKey"


@pytest.mark.parametrize("method, url", PAYMENT_REQUESTS)
async def test_missing_api_key(
    client: AsyncClient,
    api_payment_service: AsyncMock,
    method: str,
    url: str,
):
    """The POST has no body either: 401 must come before validation errors."""
    del client.headers["X-API-Key"]

    assert_unauthorized(await client.request(method, url))
    assert api_payment_service.mock_calls == []


@pytest.mark.parametrize("method, url", PAYMENT_REQUESTS)
@pytest.mark.parametrize(
    "key",
    [b"", b"wrong-key", b"test-api-key-2", "ключ".encode()],
    ids=["empty", "wrong", "valid_prefix", "non_ascii"],
)
async def test_invalid_api_key(
    client: AsyncClient,
    api_payment_service: AsyncMock,
    method: str,
    url: str,
    key: bytes,
):
    response = await client.request(method, url, headers={b"X-API-Key": key})

    assert_unauthorized(response)
    assert api_payment_service.mock_calls == []


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_health_is_public(client: AsyncClient, method: str):
    del client.headers["X-API-Key"]

    response = await client.request(method, "/health")

    assert response.status_code == http_status.HTTP_200_OK
