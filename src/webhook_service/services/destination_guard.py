import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from src.webhook_service.exceptions import WebhookDeliveryError

Resolver = Callable[[str], Awaitable[list[str]]]

# NAT64 well-known prefix: 64:ff9b::7f00:1 reaches 127.0.0.1 through a
# NAT64 gateway, so the embedded IPv4 address is the one to check.
NAT64_NETWORK = ipaddress.IPv6Network("64:ff9b::/96")


async def resolve_host(host: str) -> list[str]:
    """Return the unique IP addresses ``host`` resolves to."""
    # execute DNS query without blocking other asynchronous tasks.
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    # extracts the socket address.
    return sorted({info[4][0] for info in infos})


def is_public_address(address: str) -> bool:
    """
    Whether ``address`` is routable on the public internet.

    Loopback, private, link-local (cloud metadata), CGNAT, multicast,
    reserved and other special-purpose ranges are not.
    """
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        # IPv6 forms of an IPv4 address are checked as that IPv4 address.
        # ::ffff:127.0.0.1 is unwrapped explicitly so the check never depends
        # on how a Python version classifies IPv4-mapped addresses.
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip in NAT64_NETWORK:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    # is_global is True for multicast ranges, which are never a valid target.
    return ip.is_global and not ip.is_multicast


class DestinationGuard:
    """
    Allows webhooks only to public addresses (SSRF protection).

    The webhook URL comes from the client; without this check the worker
    could be made to send requests into the internal network (databases,
    message broker, cloud metadata). ``allow_private_urls`` turns the check
    off for local development, where the receiver runs on localhost or in
    Docker.
    """

    def __init__(
        self,
        *,
        allow_private_urls: bool = False,
        resolver: Resolver = resolve_host,
    ):
        self._allow_private_urls = allow_private_urls
        self._resolve = resolver

    @property
    def allow_private_urls(self) -> bool:
        return self._allow_private_urls

    async def check(self, url: str) -> None:
        """
        Raise ``WebhookDeliveryError`` unless every address of the URL's
        host is public.

        Call it before each attempt, since DNS may change between retries.
        All addresses are checked because the HTTP client may connect to any.
        """
        if self._allow_private_urls:
            return

        # extract the host from url.
        host = urlsplit(url).hostname
        if not host:
            raise WebhookDeliveryError(url, "URL has no host", retryable=False)

        try:
            # extracts the socket address form host, which may be IPv4 or IPv6.
            addresses = await self._resolve(host)
        except socket.gaierror as exc:
            # DNS failures are often temporary; a missing domain still
            # ends in the DLQ once the attempts run out.
            raise WebhookDeliveryError(
                url,
                f"DNS lookup failed: {exc}",
                retryable=True,
            ) from exc

        # check that every address is public; block if any are not.
        blocked = [address for address in addresses if not is_public_address(address)]
        if blocked or not addresses:
            raise WebhookDeliveryError(
                url,
                "destination is not a public address: "
                f"{', '.join(blocked) or 'no addresses'}",
                retryable=False,
            )
