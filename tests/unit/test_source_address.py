"""T50: the source address used by the per-source login limit (ADR-0010)."""

from ipaddress import ip_network

import pytest

from lease_rag.api.client_address import UNKNOWN_SOURCE, client_address

PROXIES = (ip_network("10.0.0.0/24"), ip_network("fd00::/64"))


@pytest.mark.parametrize(
    ("peer", "forwarded_for", "proxies", "expected"),
    [
        # No trusted proxy configured: the header is ignored.
        ("198.51.100.7", "203.0.113.1", (), "198.51.100.7"),
        # Peer not in the list: the header is ignored.
        ("198.51.100.7", "203.0.113.1", PROXIES, "198.51.100.7"),
        # Trusted peer, no header.
        ("10.0.0.2", None, PROXIES, "10.0.0.2"),
        # Trusted peer: the right-most hop that is not a trusted proxy.
        ("10.0.0.2", "203.0.113.9, 203.0.113.1", PROXIES, "203.0.113.1"),
        ("10.0.0.2", "203.0.113.1, 10.0.0.3", PROXIES, "203.0.113.1"),
        # Every hop trusted: the request started in the proxy tier.
        ("10.0.0.2", "10.0.0.3, 10.0.0.4", PROXIES, "10.0.0.2"),
        # A malformed hop falls back to the peer, so no client picks its own source.
        ("10.0.0.2", "203.0.113.1, not-an-address", PROXIES, "10.0.0.2"),
        # IPv6 is normalized; an IPv4 hop is never matched against an IPv6 network.
        ("fd00::1", "2001:DB8::0001", PROXIES, "2001:db8::1"),
        # Unparseable or missing peer.
        ("testclient", None, (), UNKNOWN_SOURCE),
        (None, "203.0.113.1", PROXIES, UNKNOWN_SOURCE),
    ],
)
def test_t50_source_address(
    peer: str | None, forwarded_for: str | None, proxies: tuple, expected: str
) -> None:
    assert client_address(peer, forwarded_for, proxies) == expected


def test_t50_an_oversized_header_falls_back_to_the_peer() -> None:
    assert client_address("10.0.0.2", "203.0.113.1," * 100, PROXIES) == "10.0.0.2"


def test_t50_too_many_hops_fall_back_to_the_peer() -> None:
    header = ",".join(["203.0.113.1"] * 17)
    assert len(header) <= 1024
    assert client_address("10.0.0.2", header, PROXIES) == "10.0.0.2"
