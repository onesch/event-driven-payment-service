import pytest
from unittest.mock import AsyncMock

from src.webhook_service.services.destination_guard import (
    DestinationGuard,
)


WEBHOOK_URL = "https://merchant.example.com/webhooks/payments"
PUBLIC_IP = "93.184.216.34"

# Addresses the worker must never send a webhook to.
NON_PUBLIC_ADDRESSES = [
    pytest.param("127.0.0.1", id="loopback"),
    pytest.param("10.0.0.5", id="private_10"),
    pytest.param("172.18.0.3", id="private_172_docker"),
    pytest.param("192.168.1.1", id="private_192"),
    pytest.param("169.254.169.254", id="cloud_metadata"),
    pytest.param("100.64.0.1", id="cgnat"),
    pytest.param("0.0.0.0", id="unspecified"),
    pytest.param("224.0.0.1", id="multicast"),
    pytest.param("255.255.255.255", id="broadcast"),
    pytest.param("ff02::1", id="multicast_v6"),
    pytest.param("::1", id="loopback_v6"),
    pytest.param("fd00::1", id="private_v6"),
    pytest.param("fe80::1", id="link_local_v6"),
    pytest.param("::ffff:127.0.0.1", id="ipv4_mapped_loopback"),
    pytest.param("64:ff9b::7f00:1", id="nat64_loopback"),
    pytest.param("64:ff9b::a9fe:a9fe", id="nat64_cloud_metadata"),
]


@pytest.fixture
def resolver() -> AsyncMock:
    """DNS stub: the webhook host resolves to a public address by default."""
    return AsyncMock(return_value=[PUBLIC_IP])


@pytest.fixture
def guard(resolver) -> DestinationGuard:
    return DestinationGuard(resolver=resolver)
