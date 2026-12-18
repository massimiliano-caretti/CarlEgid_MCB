"""
Owner decisions on network access (review 2026-10-11):

  - reverse proxy (server.trusted_proxy, none by default): a request from this computer carrying proxy headers is
    refused instead of counting as the owner; a trusted proxy's X-Forwarded-For gives the real client, which follows
    the normal rules (a LAN client signs in and is no owner); the same headers from any other peer are ignored;
  - DNS rebinding: the interface server answers only at this computer's addresses / names / allowed_hosts
    (server.interface_host_check); webhooks connect to the very address that was checked (server.rebinding_guard);
  - routes: /api/files/{id}/table only for the owner of the file's chat, /api/system/resources owner only, the MCP
    connector test of the doctor only through POST;
  - network users: speech text at most server.network_tts_max_chars (20,000), a smaller audio, one heavy request at a
    time (429), the owner unlimited.
"""

from __future__ import annotations

import asyncio
import http.client
import sys
import threading
from functools import partial
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from engine.api.network_limits import HeavyJobs, check_tts_text
from engine.security.auth.access_policy import Access, forwarded_client, trusted_networks

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


# --------------------------------------------------------------------------- #
# Reverse proxy
# --------------------------------------------------------------------------- #

def _headers(**values):
    return Headers({name.replace("_", "-"): value for name, value in values.items()})


def test_forwarded_client_rules():
    none = trusted_networks([])
    # no trusted proxy: a direct local request is the owner's, proxy headers from this computer are refused
    assert forwarded_client("127.0.0.1", _headers(), none) == ("127.0.0.1", None)
    client, problem = forwarded_client("127.0.0.1", _headers(x_forwarded_for="192.168.1.50"), none)
    assert problem and problem[0] == 403 and "trusted_proxy" in problem[1]
    assert forwarded_client("127.0.0.1", _headers(x_real_ip="8.8.8.8"), none)[1][0] == 403
    # any other peer: its headers are ignored (anybody can write them)
    assert forwarded_client("192.168.1.50", _headers(x_forwarded_for="127.0.0.1"), none) == ("192.168.1.50", None)

    trusted = trusted_networks(["127.0.0.1", "not an address", "10.0.0.0/24"])
    assert len(trusted) == 2
    assert forwarded_client("127.0.0.1", _headers(x_forwarded_for="192.168.1.50"), trusted) == ("192.168.1.50", None)
    # the rightmost entry that is not a trusted proxy: what the client wrote on the left is not believed
    assert forwarded_client("127.0.0.1", _headers(x_forwarded_for="127.0.0.1, 192.168.1.60, 10.0.0.7"),
                            trusted) == ("192.168.1.60", None)
    assert forwarded_client("127.0.0.1", _headers(x_forwarded_for="[::1]:443"), trusted)[0] == "::1"
    assert forwarded_client("127.0.0.1", _headers(x_forwarded_for="garbage"), trusted)[1][0] == 400
    assert forwarded_client("127.0.0.1", _headers(forwarded="for=1.2.3.4"), trusted)[1][0] == 403   # no XFF
    assert forwarded_client("127.0.0.1", _headers(), trusted) == ("127.0.0.1", None)   # the proxy's computer itself
    # a proxy on another computer cannot make its client this computer
    assert forwarded_client("10.0.0.2", _headers(x_forwarded_for="127.0.0.1"), trusted) == ("10.0.0.2", None)


def test_proxied_local_requests_are_refused_unless_the_proxy_is_trusted(isolated_settings):
    from engine.main import create_app

    isolated_settings.server.single_address = False      # no forwarding page: nothing from this computer is trusted
    with TestClient(create_app(), client=LOCAL) as local:
        assert local.get("/api/config").json()["access"]["owner"] is True                    # unchanged
        refused = local.get("/api/config", headers={"X-Forwarded-For": "192.168.1.50"})
        assert refused.status_code == 403 and "trusted_proxy" in refused.json()["detail"]

    isolated_settings.server.single_address = True       # the page forwards /api/: this computer's proxy is trusted
    with TestClient(create_app(), client=LOCAL) as local:
        forwarded = local.get("/api/config", headers={"X-Forwarded-For": "192.168.1.50"}).json()["access"]
        assert forwarded["owner"] is False and forwarded["local"] is False                # the device, never the owner
        assert local.get("/api/config", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403    # Internet
    isolated_settings.server.single_address = False

    isolated_settings.server.trusted_proxy = ["127.0.0.1"]
    with TestClient(create_app(), client=LOCAL) as local:
        proxied = local.get("/api/config", headers={"X-Forwarded-For": "192.168.1.50"}).json()["access"]
        assert proxied["owner"] is False and proxied["local"] is False                  # a network user now
        assert local.get("/api/conversations", headers={"X-Forwarded-For": "192.168.1.50"}).status_code == 401
        assert local.get("/api/config", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403    # Internet
        assert local.get("/api/config").json()["access"]["owner"] is True               # direct: still the owner


# --------------------------------------------------------------------------- #
# DNS rebinding: interface server, webhooks
# --------------------------------------------------------------------------- #

def _interface(**options):
    sys.path.insert(0, str(PROJECT_ROOT / "interface"))
    import serve_interface

    handler = partial(serve_interface.InterfaceRequestHandler, engine_port=8780, scheme="http", **options)
    server = serve_interface.InterfaceServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, serve_interface


def _status(port, host):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.putrequest("GET", "/runtime-config.json", skip_host=True)
    connection.putheader("Host", host)
    connection.endheaders()
    response = connection.getresponse()
    response.read()
    connection.close()
    return response.status


def test_interface_server_refuses_foreign_host_names():
    server, module = _interface(extra_host_names=("carlegid.home.lan",))
    try:
        port = server.server_address[1]
        for host in (f"127.0.0.1:{port}", f"localhost:{port}", "192.168.1.10:8781", "[::1]:8781",
                     "carlegid.home.lan:8781", "app.localhost"):
            assert _status(port, host) == 200, host
        assert _status(port, "attacker.example:8781") == 421
        assert _status(port, "carlegid.home.lan.attacker.example") == 421
        assert module.host_allowed(None) and not module.host_allowed("")
    finally:
        server.shutdown()
        server.server_close()
    server, _ = _interface(host_check=False)                          # server.interface_host_check: false
    try:
        assert _status(server.server_address[1], "attacker.example") == 200
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def fake_dns(monkeypatch):
    table = {"hooks.example.com": ["93.184.216.34"]}

    async def getaddrinfo(self, host, port, *args, **kwargs):
        return [(2, 1, 6, "", (address, port)) for address in table.get(host, [host])]

    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", getaddrinfo)
    return table


def _recording_client():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


def test_webhook_connects_to_the_checked_address(services, fake_dns):
    from engine.integrations.webhooks import pinned_request, send_event

    url, host, extensions = pinned_request("https://hooks.example.com:8443/x?a=1", "93.184.216.34")
    assert url == "https://93.184.216.34:8443/x?a=1" and host == {"Host": "hooks.example.com:8443"}
    assert extensions == {"sni_hostname": "hooks.example.com"}                 # TLS checks the real name
    assert pinned_request("http://h.example/x", "2001:db8::1")[0] == "http://[2001:db8::1]/x"

    endpoint, _ = services.webhooks.create("n8n", "https://hooks.example.com/x")
    client, seen = _recording_client()
    assert asyncio.run(send_event(services, endpoint, "webhook.test", {"event": "x"}, client=client)) == "ok (200)"
    request = seen[0]
    assert request.url.host == "93.184.216.34" and request.headers["host"] == "hooks.example.com"
    assert request.extensions.get("sni_hostname") == "hooks.example.com"

    fake_dns["hooks.example.com"] = ["10.0.0.5"]                              # the name now points inside
    client, seen = _recording_client()
    status = asyncio.run(send_event(services, endpoint, "webhook.test", {"event": "x"}, client=client))
    assert status.startswith("refused") and seen == []

    fake_dns["hooks.example.com"] = ["93.184.216.34"]
    services.settings.server.rebinding_guard = False                           # off: the name is resolved by httpx
    client, seen = _recording_client()
    asyncio.run(send_event(services, endpoint, "webhook.test", {"event": "x"}, client=client))
    assert seen[0].url.host == "hooks.example.com"


# --------------------------------------------------------------------------- #
# Routes: table, resources, doctor
# --------------------------------------------------------------------------- #

def _register(client, username, **headers):
    response = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase"}, **headers)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_table_only_for_the_chat_owner_resources_owner_only_doctor_mcp_by_post(isolated_settings, monkeypatch):
    from engine.main import create_app
    from engine.maintenance import doctor

    calls = []

    async def fake_checks(services, project=None, mcp_diagnose=False):
        calls.append((project, mcp_diagnose))
        return {"checks": [], "status": "ok"}
    monkeypatch.setattr(doctor, "run_checks", fake_checks)

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        anna, bruno = _register(local, "anna"), _register(local, "bruno")
        chat = local.post("/api/conversations", json={}, headers=anna).json()
        uploaded = local.post("/api/files/upload", data={"conversation_id": chat["id"]},
                              files={"file": ("data.csv", b"a,b\n1,2\n3,4\n")}, headers=anna).json()
        table = local.get(f"/api/files/{uploaded['id']}/table", headers=anna)
        assert table.status_code == 200 and table.json()["total"] == 2
        assert local.get(f"/api/files/{uploaded['id']}/table", headers=bruno).status_code == 404
        assert local.get(f"/api/files/{uploaded['id']}/table").status_code == 404     # the guest: not their chat

        lan = TestClient(app, client=LAN)
        network = _register(lan, "netuser")
        assert lan.get("/api/system/resources", headers=network).status_code == 403
        assert local.get("/api/system/resources").status_code == 200

        assert local.get("/api/system/doctor", params={"mcp": "true"}).status_code == 405    # never by GET
        assert calls == []
        assert local.get("/api/system/doctor").status_code == 200
        assert local.post("/api/system/doctor", json={"mcp": True, "project": "/p"}).status_code == 200
        assert calls == [(None, False), ("/p", True)]
        assert lan.post("/api/system/doctor", json={"mcp": True}, headers=network).status_code == 403


# --------------------------------------------------------------------------- #
# Network user limits
# --------------------------------------------------------------------------- #

def test_heavy_jobs_one_at_a_time_per_network_user():
    settings = type("S", (), {"server": type("V", (), {"network_heavy_jobs_per_user": 1})()})()
    jobs = HeavyJobs()
    network = Access(user={"id": "u1", "role": "user"}, local=False)
    other = Access(user={"id": "u2", "role": "user"}, local=False)
    owner = Access(user=None, local=True)

    async def scenario():
        async with jobs.slot(settings, network):
            with pytest.raises(HTTPException) as refused:
                async with jobs.slot(settings, network):
                    pass
            assert refused.value.status_code == 429
            async with jobs.slot(settings, other):                   # another user is not affected
                pass
            async with jobs.slot(settings, owner), jobs.slot(settings, owner):   # the owner: no limit
                pass
        assert jobs.running("u1") == 0
        async with jobs.slot(settings, network):                      # free again
            pass
        settings.server.network_heavy_jobs_per_user = 0               # 0 = no limit
        async with jobs.slot(settings, network), jobs.slot(settings, network):
            pass
    asyncio.run(scenario())


def test_speech_limits_for_network_users(isolated_settings):
    from engine.main import create_app

    network = Access(user={"id": "u1", "role": "user"}, local=False)
    with pytest.raises(HTTPException) as refused:
        check_tts_text(isolated_settings, network, "x" * 20_001)
    assert refused.value.status_code == 413
    check_tts_text(isolated_settings, network, "x" * 20_000)
    check_tts_text(isolated_settings, Access(user=None, local=True), "x" * 100_000)      # the owner: no limit

    isolated_settings.server.network_audio_max_mb = 0.001                      # about 1 KB
    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        services = app.state.services
        services.tts.synthesize = lambda text, voice, speed, pitch: b"RIFFwav"
        lan = TestClient(app, client=LAN)
        headers = _register(lan, "netuser")
        long_text = {"text": "word " * 5000}                                   # 25,000 characters
        assert lan.post("/api/speech/synthesize", json=long_text, headers=headers).status_code == 413
        assert lan.post("/api/speech/synthesize", json={"text": "hello"}, headers=headers).status_code == 200
        assert local.post("/api/speech/synthesize", json=long_text).status_code == 200      # the owner
        audio = {"audio": ("note.wav", b"\0" * 4096, "audio/wav")}
        assert lan.post("/api/speech/transcribe", files=audio, headers=headers).status_code == 413
