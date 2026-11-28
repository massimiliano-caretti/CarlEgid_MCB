"""Pinned-IP HTTP client (engine/core/platform/pinned_http.py): checked once, connected to the checked address."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.core.platform.pinned_http import PinnedRefused, PinnedTransport, pin_target, pinned_client


def test_pin_target_keeps_the_name_for_host_and_tls():
    url, headers, extensions = pin_target("https://hooks.example.com:8443/x?a=1", "93.184.216.34", {"X": "1"})
    assert url == "https://93.184.216.34:8443/x?a=1"
    assert headers == {"X": "1", "Host": "hooks.example.com:8443"}
    assert extensions == {"sni_hostname": "hooks.example.com"}
    assert pin_target("http://h.example/x", "2001:db8::1", {})[0] == "http://[2001:db8::1]/x"
    assert pin_target("http://h.example/x", None, {"X": "1"}) == ("http://h.example/x", {"X": "1"}, {})


def _transport(table: dict[str, tuple[str | None, str | None]]):
    seen, checked = [], []

    async def check(url: str):
        checked.append(url)
        return table[httpx.URL(url).host]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/moved":
            return httpx.Response(302, headers={"Location": "https://inside.example/y"})
        return httpx.Response(200, text="ok")

    return PinnedTransport(check, inner=httpx.MockTransport(handler)), seen, checked


def test_every_request_is_checked_and_connects_to_the_checked_address():
    transport, seen, checked = _transport({"site.example": (None, "93.184.216.34")})

    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await client.get("https://site.example/page")
    assert asyncio.run(run()).text == "ok"
    request = seen[0]
    assert request.url.host == "93.184.216.34" and request.headers["host"] == "site.example"
    assert request.extensions["sni_hostname"] == "site.example"
    assert checked == ["https://site.example/page"]


def test_a_refused_address_is_never_contacted_redirects_included():
    transport, seen, _ = _transport({"site.example": (None, "93.184.216.34"),
                                     "inside.example": ("internal network address", None)})

    async def run():
        async with httpx.AsyncClient(transport=transport, follow_redirects=True) as client:
            await client.get("https://site.example/moved")
    with pytest.raises(PinnedRefused, match="internal network address"):
        asyncio.run(run())
    assert [r.url.host for r in seen] == ["93.184.216.34"]


def test_no_address_means_the_name_is_used_as_is():
    transport, seen, _ = _transport({"site.example": (None, None)})

    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("http://site.example/")
    asyncio.run(run())
    assert seen[0].url.host == "site.example" and "sni_hostname" not in seen[0].extensions


def test_pinned_client_uses_the_transport():
    async def check(url):
        return None, None

    async def run():
        async with pinned_client(check, timeout=5) as client:
            return client._transport
    assert isinstance(asyncio.run(run()), PinnedTransport)
