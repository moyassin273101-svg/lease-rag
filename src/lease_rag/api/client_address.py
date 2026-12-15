"""The source address of a request, for the per-source login limit (ADR-0010).

The socket peer is the source. ``X-Forwarded-For`` is believed only when the peer is one of the
configured trusted proxies; then the right-most address that is not itself a trusted proxy is
the source (every hop to its right was added by a proxy we trust). Anything malformed falls back
to the peer, so a client cannot choose its own source by sending the header. Uvicorn's own
proxy-header handling is off (``--no-proxy-headers``), so this is the only rule.
"""

from collections.abc import Sequence
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address
from typing import Final

Network = IPv4Network | IPv6Network

UNKNOWN_SOURCE: Final = "unknown"
_MAX_HEADER_LENGTH: Final = 1024
_MAX_HOPS: Final = 16


def _parse(value: str) -> IPv4Address | IPv6Address | None:
    try:
        return ip_address(value.strip())
    except ValueError:
        return None


def _trusted(address: IPv4Address | IPv6Address, proxies: Sequence[Network]) -> bool:
    return any(address.version == network.version and address in network for network in proxies)


def client_address(
    peer: str | None, forwarded_for: str | None, trusted_proxies: Sequence[Network]
) -> str:
    """The address to count failed logins against, as a normalized string."""
    peer_address = None if peer is None else _parse(peer)
    if peer_address is None:
        return UNKNOWN_SOURCE
    if not trusted_proxies or not forwarded_for or not _trusted(peer_address, trusted_proxies):
        return str(peer_address)
    if len(forwarded_for) > _MAX_HEADER_LENGTH:
        return str(peer_address)
    hops = forwarded_for.split(",")
    if len(hops) > _MAX_HOPS:
        return str(peer_address)
    for hop in reversed(hops):
        address = _parse(hop)
        if address is None:
            return str(peer_address)
        if not _trusted(address, trusted_proxies):
            return str(address)
    # Every hop is a trusted proxy: the request started inside the proxy tier.
    return str(peer_address)
