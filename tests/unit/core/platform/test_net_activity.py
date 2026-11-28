"""
The WEB icon's source (engine/core/platform/net_activity.py, TODO 8b): httpx requests to the Internet and the "web"
tools count while they run; local hosts never count; a streamed answer counts until its body is closed.
"""

from __future__ import annotations

import asyncio
import types

import httpx
import pytest

from engine.core.platform import net_activity as na


@pytest.fixture(autouse=True)
def clean():
    na.reset()
    yield
    na.reset()


@pytest.mark.parametrize("host, local", [
    ("localhost", True), ("127.0.0.1", True), ("192.168.1.20", True), ("10.0.0.5", True), ("::1", True),
    ("[fe80::1]", True), ("nas", True), ("homeassistant.local", True), ("printer.lan", True),
    ("it.wikipedia.org", False), ("8.8.8.8", False), ("html.duckduckgo.com", False),
])
def test_local_hosts(host, local):
    assert na.is_local(host) is local


def test_tools_and_requests_are_reported_and_end(monkeypatch):
    assert na.snapshot()["active"] is False
    with na.tool_use(types.SimpleNamespace(name="web_search", group="web")):
        token = na.begin("it.wikipedia.org")
        view = na.snapshot()
        assert view["active"] and view["what"] == ["web_search", "it.wikipedia.org"] and view["since"]
        na.end(token)
    with na.tool_use(types.SimpleNamespace(name="read_file", group="files")):
        assert na.snapshot()["active"] is False
    view = na.snapshot()
    assert view["active"] is False and view["last_at"] and view["since"] is None
    stale = na.begin("old.example.com")
    assert na.snapshot(now=na._active[stale][1] + na.STALE_S + 1)["active"] is False


def test_httpx_transports_count_internet_hosts_until_the_body_is_closed(monkeypatch):
    seen = []

    async def fake_send(self, request):
        seen.append(na.snapshot()["what"])
        return httpx.Response(200, stream=httpx.ByteStream(b"hello"), request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_send)
    monkeypatch.setattr(na, "_installed", False)
    original_sync = httpx.HTTPTransport.handle_request
    try:
        na.install()

        async def go():
            async with httpx.AsyncClient() as client:
                async with client.stream("GET", "https://example.com/page") as response:
                    assert na.snapshot()["what"] == ["example.com"]          # streaming: still counted
                    await response.aread()
                assert na.snapshot()["active"] is False                      # body closed
                await client.get("http://127.0.0.1:8770/api/ready")          # local: never counted
        asyncio.run(go())
        assert seen == [["example.com"], []]
    finally:
        httpx.HTTPTransport.handle_request = original_sync


def test_the_sync_transport_counts_too(monkeypatch):
    def fake_send(self, request):
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"), request=request)

    original_async = httpx.AsyncHTTPTransport.handle_async_request
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_send)
    monkeypatch.setattr(na, "_installed", False)
    try:
        na.install()
        with httpx.Client() as client:
            with client.stream("GET", "https://example.org/") as response:
                assert na.snapshot()["what"] == ["example.org"]
                assert response.read() == b"ok"
            assert na.snapshot()["active"] is False
    finally:
        httpx.AsyncHTTPTransport.handle_async_request = original_async


def test_mcp_w_uses_count_for_web_and_for_the_mcp_light():
    with na.using("Parallel Search: web_search", kind="mcp"):
        view = na.snapshot()
        assert view["active"] and view["mcp"]["active"] and view["mcp"]["what"] == ["Parallel Search: web_search"]
    with na.using("web_search"):
        view = na.snapshot()
        assert view["active"] and view["mcp"]["active"] is False and view["mcp"]["recent"] is True   # just ended
    assert na.snapshot(now=na._last_at["mcp"] + na.RECENT_S + 1)["mcp"]["recent"] is False


def test_the_mcp_sdks_httpx2_is_counted_too(monkeypatch):
    httpx2 = pytest.importorskip("httpx2")

    async def fake_send(self, request):
        return httpx2.Response(200, stream=httpx2.ByteStream(b"{}"), request=request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_send)
    original = (httpx.AsyncHTTPTransport.handle_async_request, httpx.HTTPTransport.handle_request)
    monkeypatch.setattr(na, "_installed", False)
    try:
        na.install()

        async def go():
            async with httpx2.AsyncClient() as client:
                async with client.stream("POST", "https://search.parallel.ai/mcp") as response:
                    assert na.snapshot()["what"] == ["search.parallel.ai"]
                    await response.aread()
        asyncio.run(go())
        assert na.snapshot()["active"] is False
    finally:
        httpx.AsyncHTTPTransport.handle_async_request, httpx.HTTPTransport.handle_request = original
