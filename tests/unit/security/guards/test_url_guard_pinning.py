"""
The SSRF guard returns the address it checked (engine/security/guards/url_guard.py checked_address,
server_checked_address), so that the request connects to it (DNS rebinding); the rules are unchanged: owner-typed
addresses may be private or loopback but never CarlEgid's own ports, link-local / metadata or reserved addresses;
a server-discovered address on another host must be public https. refusing() turns a check into one that raises
UrlRefused for the pinned transports; problem_only() into one for guard_hooks().
"""

from __future__ import annotations

import asyncio

import pytest

from engine.security.guards import url_guard
from engine.security.guards.url_guard import UrlRefused

PORTS = {8780, 8781}
DNS = {"mcp.example.com": ["93.184.216.34", "93.184.216.40"], "nas.lan": ["192.168.1.5"],
       "mixed.example.com": ["93.184.216.34", "169.254.169.254"], "local.example.com": ["127.0.0.1"],
       "v6.example.com": ["2606:2800:220:1:248:1893:25c8:1946"]}


async def resolver(host, port):
    if host not in DNS:
        raise OSError("unknown host")
    return DNS[host]


def checked(url, **options):
    return asyncio.run(url_guard.checked_address(url, resolver=resolver, ports=PORTS, **options))


def server_checked(url, owner="https://mcp.example.com/mcp"):
    return asyncio.run(url_guard.server_checked_address(url, owner, resolver=resolver, ports=PORTS))


def test_the_first_checked_address_is_returned_for_a_name():
    assert checked("https://mcp.example.com/mcp", allow_private=False) == (None, "93.184.216.34")
    assert checked("https://v6.example.com/", allow_private=False) == (None, "2606:2800:220:1:248:1893:25c8:1946")
    assert checked("http://nas.lan:9000/mcp", allow_private=True) == (None, "192.168.1.5")


def test_an_address_literal_has_nothing_to_pin():
    assert checked("http://192.168.1.5:9000/mcp", allow_private=True) == (None, None)
    assert checked("http://127.0.0.1:8000/mcp", allow_private=True) == (None, None)


@pytest.mark.parametrize("url, options", [
    ("http://mixed.example.com/", {"allow_private": True}),                 # one bad address is enough
    ("http://local.example.com:8780/", {"allow_private": True}),            # CarlEgid itself
    ("http://nas.lan/", {"allow_private": False}),
    ("http://mcp.example.com/", {"allow_private": False, "require_https": True}),
    ("http://unknown.example.com/", {"allow_private": True}),
    ("ftp://mcp.example.com/", {"allow_private": True}),
])
def test_a_refusal_carries_no_address(url, options):
    problem, address = checked(url, **options)
    assert problem and address is None


def test_url_problem_and_server_url_problem_keep_their_answers():
    assert asyncio.run(url_guard.url_problem("http://nas.lan/", allow_private=True, resolver=resolver)) is None
    assert "internal network" in asyncio.run(url_guard.url_problem("http://nas.lan/", allow_private=False,
                                                                    resolver=resolver))
    assert asyncio.run(url_guard.server_url_problem("https://mcp.example.com/x", "https://mcp.example.com/mcp",
                                                    resolver=resolver, ports=PORTS)) is None


def test_server_controlled_addresses_follow_the_same_host_rule():
    assert server_checked("https://mcp.example.com/.well-known/x") == (None, "93.184.216.34")
    assert server_checked("http://nas.lan:9000/token", owner="http://nas.lan:9000/mcp") == (None, "192.168.1.5")
    assert server_checked("https://nas.lan/token")[0]                       # another host: public https only
    assert server_checked("http://v6.example.com/token")[0]                 # another host: https only
    assert server_checked("https://v6.example.com/token") == (None, "2606:2800:220:1:248:1893:25c8:1946")


def test_refusing_raises_url_refused_and_problem_only_returns_the_reason():
    async def check(url):
        return await url_guard.checked_address(url, allow_private=True, resolver=resolver, ports=PORTS)

    pinned = url_guard.refusing(check)
    assert asyncio.run(pinned("http://nas.lan/")) == (None, "192.168.1.5")
    with pytest.raises(UrlRefused, match="link-local"):
        asyncio.run(pinned("http://mixed.example.com/"))
    hook_check = url_guard.problem_only(check)
    assert asyncio.run(hook_check("http://nas.lan/")) is None
    assert "CarlEgid itself" in asyncio.run(hook_check("http://local.example.com:8781/"))
