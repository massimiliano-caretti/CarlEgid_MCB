"""
A page or an image download has a deadline from connection to last byte (engine/tools/web/web.py PAGE_DEADLINE_S).
Live 2026-12-14: a public statistics site trickled its page and fetch_webpage read it for over 7 minutes (httpx's
timeout bounds each read only); the turns after it waited behind that turn. Fakes only: no network.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx

from engine.tools.web import web


class Trickle(httpx.AsyncByteStream):
    """A body that sends a few bytes, then a few more every 0.05 s, for ever."""

    async def __aiter__(self):
        yield b"<html><body>"
        while True:
            await asyncio.sleep(0.05)
            yield b"<p>more</p>"


def slow_client(content_type: str):
    real = httpx.AsyncClient

    def handler(request):
        return httpx.Response(200, headers={"content-type": content_type}, stream=Trickle())

    def make(*args, **kwargs):
        kwargs.pop("event_hooks", None)
        return real(transport=httpx.MockTransport(handler), timeout=kwargs.get("timeout"),
                    headers=kwargs.get("headers"), follow_redirects=True)
    return make


async def _status(*_args, **_kwargs):
    return None


def context():
    return SimpleNamespace(restricted=False, status=_status, conversation_id="c1", services=None)


def test_a_trickling_page_ends_at_the_deadline(monkeypatch):
    monkeypatch.setattr(web, "PAGE_DEADLINE_S", 0.3)
    monkeypatch.setattr(web, "network_limits", lambda ctx: {})
    monkeypatch.setattr(web.httpx, "AsyncClient", slow_client("text/html"))
    result = asyncio.run(asyncio.wait_for(web.FetchWebpageTool().run({"url": "https://example.org/"}, context()), 5))
    assert not result.ok and "did not finish loading" in result.output


def test_a_trickling_image_ends_at_the_deadline(monkeypatch):
    monkeypatch.setattr(web, "PAGE_DEADLINE_S", 0.3)
    monkeypatch.setattr(web, "network_limits", lambda ctx: {})
    monkeypatch.setattr(web.httpx, "AsyncClient", slow_client("image/png"))
    tool = next(cls for cls in vars(web).values()
                if isinstance(cls, type) and issubclass(cls, web.Tool) and getattr(cls, "name", "") == "look_at_image_url")
    result = asyncio.run(asyncio.wait_for(tool().run({"url": "https://example.org/a.png"}, context()), 5))
    assert not result.ok and "did not finish downloading" in result.output
