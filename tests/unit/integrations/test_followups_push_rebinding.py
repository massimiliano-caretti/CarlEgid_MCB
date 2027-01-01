"""
Push notifications and DNS rebinding (server.rebinding_guard, on by default): the endpoint of a network user's
subscription is checked at send time AND the POST connects to the very address that was checked (the name kept in
the Host header and in the TLS server name), so a name that changes its address between the check and the
connection cannot send the request into the local network. Off: the name is resolved again by the HTTP client, as
before. The owner's subscriptions are not checked, so not pinned.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.core.platform.network import resolve_public_url
from engine.integrations import push_notifications, webpush_lite
from engine.integrations.push_notifications import PushService

SUBSCRIPTION = {"endpoint": "https://push.example.org/sub/1", "keys": {"p256dh": "key", "auth": "secret"}}


@pytest.fixture()
def fake_dns(monkeypatch):
    table = {"push.example.org": ["93.184.216.34"]}

    async def getaddrinfo(self, host, port, *args, **kwargs):
        return [(2, 1, 6, "", (address, port)) for address in table.get(host, [host])]

    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", getaddrinfo)
    return table


def test_resolve_public_url_returns_the_checked_address(fake_dns):
    assert asyncio.run(resolve_public_url(SUBSCRIPTION["endpoint"])) == (None, "93.184.216.34")
    fake_dns["push.example.org"] = ["93.184.216.34", "192.168.1.10"]           # one internal address: refused
    problem, address = asyncio.run(resolve_public_url(SUBSCRIPTION["endpoint"]))
    assert problem and "internal network" in problem and address is None


def test_webpush_lite_connects_to_the_pinned_address(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(201)

    monkeypatch.setattr(webpush_lite, "encrypt", lambda *args, **kwargs: b"cipher")
    monkeypatch.setattr(webpush_lite, "vapid_authorization", lambda *args, **kwargs: "vapid t=x, k=y")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        status = webpush_lite.send(SUBSCRIPTION["endpoint"], "k", "a", "{}", None, "mailto:x", client=client,
                                   address="93.184.216.34")
        assert status == 201
        request = seen[-1]
        assert request.url.host == "93.184.216.34" and request.headers["host"] == "push.example.org"
        assert request.extensions.get("sni_hostname") == "push.example.org"
        webpush_lite.send(SUBSCRIPTION["endpoint"], "k", "a", "{}", None, "mailto:x", client=client)
        assert seen[-1].url.host == "push.example.org"                          # no address: the name, as before


def _service(services, tmp_path, monkeypatch, backend="builtin"):
    service = PushService(services.database, tmp_path / "push", backend=backend, settings=services.settings)
    monkeypatch.setattr(service, "public_key", lambda: "k")
    monkeypatch.setattr(webpush_lite, "load_or_create_key", lambda path: None)
    sent = []

    def fake_send(endpoint, p256dh, auth, payload, key, subject, timeout_s=15, client=None, address=None):
        sent.append((endpoint, address))
        return 201

    monkeypatch.setattr(webpush_lite, "send", fake_send)
    return service, sent


@pytest.mark.parametrize("backend", ["builtin", "pywebpush"])
def test_network_user_push_is_pinned_to_the_checked_address(services, tmp_path, monkeypatch, fake_dns, backend):
    user = services.users.register(f"lan_{backend}", "a long password 1", role="user")
    service, sent = _service(services, tmp_path, monkeypatch, backend)
    service.subscribe(user["id"], SUBSCRIPTION, restricted=True)
    assert asyncio.run(service.send(user["id"], "t", "b")) == 1
    # the pinned send goes through the built-in sender even when pywebpush is the backend (it resolves by itself)
    assert sent == [(SUBSCRIPTION["endpoint"], "93.184.216.34")]

    fake_dns["push.example.org"] = ["10.0.0.5"]                                 # the name now points inside
    assert asyncio.run(service.send(user["id"], "t", "b")) == 0 and len(sent) == 1


def test_guard_off_resolves_the_name_again(services, tmp_path, monkeypatch, fake_dns):
    user = services.users.register("lan_off", "a long password 1", role="user")
    service, sent = _service(services, tmp_path, monkeypatch)
    service.subscribe(user["id"], SUBSCRIPTION, restricted=True)
    services.settings.server.rebinding_guard = False
    assert asyncio.run(service.send(user["id"], "t", "b")) == 1
    assert sent == [(SUBSCRIPTION["endpoint"], None)]


def test_owner_subscription_is_neither_checked_nor_pinned(services, tmp_path, monkeypatch, fake_dns):
    service, sent = _service(services, tmp_path, monkeypatch)
    checked = []

    async def spy(url):
        checked.append(url)
        return None, "93.184.216.34"

    monkeypatch.setattr(push_notifications, "resolve_public_url", spy)
    service.subscribe(None, SUBSCRIPTION)
    assert asyncio.run(service.send(None, "t", "b")) == 1
    assert checked == [] and sent == [(SUBSCRIPTION["endpoint"], None)]


def test_a_notice_waits_a_day_for_an_offline_phone_with_either_sender(services, tmp_path, monkeypatch):
    pywebpush = pytest.importorskip("pywebpush")
    service, _ = _service(services, tmp_path, monkeypatch, backend="pywebpush")
    seen = {}
    monkeypatch.setattr(pywebpush, "webpush", lambda **options: seen.update(options))
    row = {"endpoint": SUBSCRIPTION["endpoint"], "p256dh": "k", "auth": "a"}
    assert service._send_one(row, "{}") is None
    assert seen["ttl"] == webpush_lite.TTL_S == 24 * 3600                       # pywebpush's own default (0) drops it
