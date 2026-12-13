import socket
import pytest

from src.webhook_service.exceptions import WebhookDeliveryError
from src.webhook_service.services.destination_guard import (
    DestinationGuard,
    is_public_address,
    resolve_host,
)
from tests.fixtures.destination_guard import (
    WEBHOOK_URL,
    PUBLIC_IP,
    NON_PUBLIC_ADDRESSES,
)


# Test cases for the address classification


@pytest.mark.parametrize(
    "address",
    [
        "8.8.8.8",
        PUBLIC_IP,
        "2606:4700:4700::1111",
        "::ffff:8.8.8.8",       # IPv4-mapped public address
        "64:ff9b::808:808",     # 8.8.8.8 via NAT64 (IPv6-only networks)
    ],
)
def test_is_public_address_accepts_public_ip(address):
    assert is_public_address(address) is True


@pytest.mark.parametrize("address", NON_PUBLIC_ADDRESSES)
def test_is_public_address_rejects_non_public_ip(address):
    assert is_public_address(address) is False


# Test cases for the host resolution


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", ["127.0.0.1"]),
        ("::1", ["::1"]),
    ],
)
async def test_resolve_host_returns_ip_literal_as_is(host, expected):
    """IP literals in the URL go through the same check without real DNS."""
    assert await resolve_host(host) == expected


# Test cases for the URL check


async def test_check_allows_public_destination(guard, resolver):
    await guard.check(WEBHOOK_URL)

    resolver.assert_awaited_once_with("merchant.example.com")


@pytest.mark.parametrize("address", NON_PUBLIC_ADDRESSES)
async def test_check_refuses_non_public_destination(guard, resolver, address):
    resolver.return_value = [address]

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await guard.check(WEBHOOK_URL)

    assert exc_info.value.retryable is False
    assert exc_info.value.url == WEBHOOK_URL
    assert address in exc_info.value.reason


async def test_check_refuses_host_with_any_non_public_address(guard, resolver):
    """The HTTP client may connect to any of the addresses, so all must be public."""
    resolver.return_value = [PUBLIC_IP, "127.0.0.1"]

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await guard.check(WEBHOOK_URL)

    assert exc_info.value.retryable is False
    assert "127.0.0.1" in exc_info.value.reason
    assert PUBLIC_IP not in exc_info.value.reason


async def test_check_refuses_host_without_addresses(guard, resolver):
    resolver.return_value = []

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await guard.check(WEBHOOK_URL)

    assert exc_info.value.retryable is False


async def test_check_refuses_url_without_host(guard, resolver):
    with pytest.raises(WebhookDeliveryError) as exc_info:
        await guard.check("http:///webhooks")

    assert exc_info.value.retryable is False
    resolver.assert_not_awaited()


async def test_check_dns_failure_is_retryable(guard, resolver):
    error = socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
    resolver.side_effect = error

    with pytest.raises(WebhookDeliveryError) as exc_info:
        await guard.check(WEBHOOK_URL)

    assert exc_info.value.retryable is True
    assert exc_info.value.__cause__ is error


async def test_check_resolves_host_on_every_call(guard, resolver):
    """DNS may change between retries (DNS rebinding)."""
    resolver.side_effect = [[PUBLIC_IP], ["127.0.0.1"]]

    await guard.check(WEBHOOK_URL)
    with pytest.raises(WebhookDeliveryError):
        await guard.check(WEBHOOK_URL)

    assert resolver.await_count == 2


async def test_check_allows_private_destination_when_enabled(resolver):
    guard = DestinationGuard(allow_private_urls=True, resolver=resolver)

    await guard.check("http://payment-api:9000/health")

    resolver.assert_not_awaited()


def test_private_destinations_are_refused_by_default():
    assert DestinationGuard().allow_private_urls is False
