"""Review r10: event triggers (webpage redirects for restricted users, IMAP timeout, HTTP error pages)."""

import asyncio
from types import SimpleNamespace

import httpx

from engine.core.platform import network
from engine.assistant.scheduler import event_triggers


def _patch_client(monkeypatch, handler):
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def test_restricted_webpage_check_does_not_follow_a_redirect_to_a_private_address(monkeypatch):
    reached = []

    def handler(request):
        reached.append(request.url.host)
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8780/secret"})
        return httpx.Response(200, text="private data")

    async def fake_check(url):
        return None if "public.example" in url else "internal network address"

    _patch_client(monkeypatch, handler)
    monkeypatch.setattr(network, "check_public_url", fake_check)
    monkeypatch.setattr(event_triggers, "check_public_url", fake_check)
    happened, state = asyncio.run(event_triggers._check_webpage({"url": "http://public.example/"}, {}, True))
    assert "127.0.0.1" not in reached
    assert happened is None and "hash" not in state and state.get("error")


def test_owner_webpage_check_still_follows_redirects(monkeypatch):
    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(302, headers={"Location": "http://site.example/new"})
        return httpx.Response(200, text="content")

    _patch_client(monkeypatch, handler)
    happened, state = asyncio.run(event_triggers._check_webpage({"url": "http://site.example/old"}, {}, False))
    assert happened is None and "hash" in state


def test_server_error_page_is_not_reported_as_a_change(monkeypatch):
    def handler(request):
        return httpx.Response(503, text="Service Unavailable")

    _patch_client(monkeypatch, handler)
    previous = {"hash": "0" * 40, "has_phrase": False}
    happened, state = asyncio.run(event_triggers._check_webpage({"url": "http://site.example/"}, previous, False))
    assert happened is None
    assert state["hash"] == previous["hash"] and state.get("error")


def test_email_event_check_uses_an_imap_timeout(monkeypatch):
    seen = {}

    class FakeImap:
        def __init__(self, host, port, **kwargs):
            seen.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def login(self, *args):
            pass

        def select(self, *args, **kwargs):
            pass

        def uid(self, *args):
            return "OK", [b""]

    from engine.tools.personal import email as email_tools
    monkeypatch.setattr(event_triggers.imaplib, "IMAP4_SSL", FakeImap)
    monkeypatch.setattr(email_tools, "_password", lambda settings: "secret")
    settings = SimpleNamespace(imap_host="imap.example", imap_port=993, username="me")
    happened, state = event_triggers._check_email_sync(settings, {"event": "email"}, {})
    assert happened is None and state == {"last_uid": 0}
    assert seen.get("timeout"), "IMAP4_SSL without a timeout can hang the scheduled task forever"
