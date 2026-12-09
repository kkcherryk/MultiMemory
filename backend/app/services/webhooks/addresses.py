"""Which addresses MultiMemory may call.

A webhook makes our server send a request to an address that a customer chose. Without checks,
someone could choose http://169.254.169.254 (the cloud's secret metadata service) or a database on
our private network, and use MultiMemory to reach it. This is called SSRF. So only public
addresses are allowed, checked when the webhook is saved and again before every send, because a
name can point somewhere else later.
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


class WebhookError(ValueError):
    """A webhook that may not be saved or called. The message is safe to show."""


def check_url(url: str, allow_private: bool) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise WebhookError("A webhook URL must start with https://")
    if parts.scheme == "http" and not allow_private:
        raise WebhookError("A webhook URL must use https.")
    if parts.username or parts.password:
        raise WebhookError("A webhook URL may not contain a user name or password.")
    if len(url) > 2000:
        raise WebhookError("The webhook URL is too long.")
    if not allow_private:
        try:
            _check_ip(ipaddress.ip_address(parts.hostname))
        except ValueError as error:
            if isinstance(error, WebhookError):
                raise
            # A name, not an address: checked when it is looked up.
            if parts.hostname.lower() in ("localhost",) or parts.hostname.endswith(".localhost"):
                raise WebhookError("A webhook URL must be a public address.") from None
    return url


def _check_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast:
        raise WebhookError("A webhook URL must be a public address.")


async def check_host(url: str, allow_private: bool) -> None:
    """Looks the name up, and refuses it if any of its addresses is private."""
    if allow_private:
        return
    host = urlsplit(url).hostname or ""
    port = urlsplit(url).port or 443
    loop = asyncio.get_running_loop()
    try:
        found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as error:
        raise WebhookError("The webhook's host name cannot be found.") from error
    for *_, address in found:
        _check_ip(ipaddress.ip_address(str(address[0]).split("%")[0]))
