"""
Mobile PWA and remote access:

  - Web Push without pywebpush: the minimal sender (cryptography only) produces aes128gcm bodies a standard decoder
    (http_ece) opens with the browser keys, and a valid ES256 VAPID token; the push service picks its backend and
    degrades to "unavailable" (in-page notifications) when nothing is installed;
  - private VPN: Tailscale / WireGuard detection with fake commands, the steps for the user (never run by CarlEgid,
    added to "To do for you"), the URLs for the phone, owner-only routes;
  - network gate: a Tailscale peer (100.64.0.0/10) counts as local network ONLY when it reached this computer at its
    own VPN address and vpn_access is on; it still has to sign in (no computer access without an admin account).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import stat
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _browser_keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return private, _b64(public), _b64(os.urandom(16))


def test_builtin_web_push_encryption_and_vapid(tmp_path):
    http_ece = pytest.importorskip("http_ece")
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    from engine.integrations import webpush_lite

    browser_private, p256dh, auth = _browser_keys()
    payload = json.dumps({"title": "CarlEgid", "body": "Risposta pronta ✅"}).encode()
    body = webpush_lite.encrypt(payload, p256dh, auth)
    assert http_ece.decrypt(body, private_key=browser_private, auth_secret=webpush_lite.b64url_decode(auth),
                            version="aes128gcm") == payload
    with pytest.raises(ValueError):
        webpush_lite.encrypt(payload, "short", auth)

    key_file = tmp_path / "push" / "vapid_private.pem"
    key = webpush_lite.load_or_create_key(key_file)
    assert stat.S_IMODE(os.stat(key_file).st_mode) == 0o600
    assert webpush_lite.public_key_b64(webpush_lite.load_or_create_key(key_file)) == webpush_lite.public_key_b64(key)
    header = webpush_lite.vapid_authorization(key, "https://fcm.googleapis.com/fcm/send/abc", "mailto:x@localhost", now=1000)
    token = header.split("t=")[1].split(",")[0]
    signing_input, signature = token.rsplit(".", 1)
    claims = json.loads(webpush_lite.b64url_decode(signing_input.split(".")[1]))
    assert claims == {"aud": "https://fcm.googleapis.com", "exp": 1000 + webpush_lite.JWT_LIFETIME_S, "sub": "mailto:x@localhost"}
    raw = webpush_lite.b64url_decode(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, signing_input.encode(), ec.ECDSA(hashes.SHA256()))       # raises when invalid
    assert header.endswith("k=" + webpush_lite.public_key_b64(key))


def test_push_service_backends_and_degradation(services, monkeypatch, tmp_path):
    from engine.integrations import webpush_lite
    from engine.integrations.push_notifications import PushService, detect_backend

    assert detect_backend() in ("pywebpush", "builtin")
    _, p256dh, auth = _browser_keys()
    subscription = {"endpoint": "https://push.example.org/sub/1", "keys": {"p256dh": p256dh, "auth": auth}}

    builtin = PushService(services.database, tmp_path / "push", backend="builtin")
    sent = []
    monkeypatch.setattr(webpush_lite, "send", lambda endpoint, p, a, payload, key, subject: sent.append(
        (endpoint, json.loads(payload))) or 201)
    builtin.subscribe(None, subscription)
    assert len(webpush_lite.b64url_decode(builtin.public_key())) == 65
    assert asyncio.run(builtin.send(None, "Done", "Answer ready", "conv-1")) == 1
    assert sent == [("https://push.example.org/sub/1", {"title": "Done", "body": "Answer ready", "conversation_id": "conv-1"})]
    monkeypatch.setattr(webpush_lite, "send", lambda *args: 410)
    assert asyncio.run(builtin.send(None, "Done", "x")) == 0 and builtin.count(None) == 0      # gone: removed

    none = PushService(services.database, tmp_path / "push2", backend=None)
    none.subscribe(None, subscription)
    assert not none.available and asyncio.run(none.send(None, "t", "b")) == 0


def test_push_key_route_reports_availability(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        body = local.get("/api/push/key").json()
        assert body["available"] is True and body["key"] and body["backend"] in ("pywebpush", "builtin")
        app.state.services.push.backend = None
        assert local.get("/api/push/key").json() == {"key": None, "available": False, "backend": None, "devices": 0}


# --------------------------------------------------------------------------- #
# Private VPN
# --------------------------------------------------------------------------- #

def _settings(lan_access=True, https=True, vpn_access=True, allowed_hosts=()):
    return SimpleNamespace(server=SimpleNamespace(lan_access=lan_access, https=https, vpn_access=vpn_access,
                                                  interface_port=8781, allowed_hosts=list(allowed_hosts)))


def test_vpn_detection_urls_and_steps():
    from engine.integrations import remote_access

    status = {"BackendState": "Running", "Self": {"TailscaleIPs": ["100.101.1.2", "fd7a:115c:a1e0::1"],
                                                  "DNSName": "pc.tail1234.ts.net."}}
    calls = []

    async def run(arguments):
        calls.append(arguments)
        if arguments[:2] == ["tailscale", "status"]:
            return 0, json.dumps(status)
        return 0, "{}"

    tools = {"tailscale": "/usr/bin/tailscale"}
    detection = asyncio.run(remote_access.detect(_settings(allowed_hosts=["pc.tail1234.ts.net"]), run=run,
                                                 which=tools.get, interfaces=lambda: {"tailscale0": ["100.101.1.2"]}))
    assert detection["tailscale"]["running"] and detection["tailscale"]["ips"] == ["100.101.1.2"]
    assert detection["urls"] == ["https://100.101.1.2:8781", "https://pc.tail1234.ts.net:8781"] and detection["ready"]
    assert [s["key"] for s in detection["steps"]] == ["phone"]
    assert all("sudo" not in " ".join(c) and c[0] == "tailscale" for c in calls)            # only read-only commands

    # nothing installed, interface not on the network: install + lan_access + phone, nothing run
    detection = asyncio.run(remote_access.detect(_settings(lan_access=False), run=run, which=lambda name: None,
                                                 interfaces=lambda: {}))
    assert not detection["ready"] and detection["urls"] == []
    assert [s["key"] for s in detection["steps"]] == ["install", "lan_access", "phone"]
    assert detection["steps"][0]["check"] == {"kind": "program", "name": "tailscale"}

    # installed but logged out; a "tailscale serve" proxy would make every request look local: flagged
    async def logged_out(arguments):
        if arguments[:2] == ["tailscale", "status"]:
            return 1, json.dumps({"BackendState": "NeedsLogin", "Self": {}})
        return 0, json.dumps({"TCP": {"443": {"HTTPS": True}}})
    detection = asyncio.run(remote_access.detect(_settings(), run=logged_out, which=tools.get, interfaces=lambda: {}))
    keys = [s["key"] for s in detection["steps"]]
    assert keys == ["up", "serve", "phone"] and detection["steps"][0]["command"] == "sudo tailscale up"

    # WireGuard already up: its private address is the URL, no Tailscale steps
    detection = asyncio.run(remote_access.detect(_settings(https=False), run=run, which={"wg": "/usr/bin/wg"}.get,
                                                 interfaces=lambda: {"wg0": ["10.8.0.2"]}))
    assert detection["urls"] == ["http://10.8.0.2:8781"] and detection["steps"] == []
    assert remote_access.install_command("Darwin").startswith("brew") and "winget" in remote_access.install_command("Windows")


def test_vpn_steps_go_to_the_user_todo_list_and_routes_are_owner_only(isolated_settings, monkeypatch):
    from engine.integrations import remote_access
    from engine.main import create_app
    from engine.memory.user_actions import user_action_store

    async def run(arguments):
        return 1, ""
    monkeypatch.setattr(remote_access, "run_command", run)
    monkeypatch.setattr(remote_access.shutil, "which", lambda name: None)
    monkeypatch.setattr(remote_access, "vpn_interface_addresses", lambda: {})

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        lan = TestClient(app, client=("192.168.1.50", 50001))
        token = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123-test-passphrase"}).json()["token"]
        assert lan.get("/api/remote", headers={"Authorization": f"Bearer {token}"}).status_code == 403
        detection = local.get("/api/remote").json()
        assert [s["key"] for s in detection["steps"]][:1] == ["install"] and detection["urls"] == []
        created = local.post("/api/remote/actions").json()["items"]
        again = local.post("/api/remote/actions").json()["items"]
        assert [i["id"] for i in created] == [i["id"] for i in again]                      # no duplicates
        store = user_action_store(app.state.services)
        titles = [i["title"] for i in store.list(None)]
        assert "Install Tailscale on this computer" in titles
        assert any(i["command"] == remote_access.install_command() for i in store.list(None))


def test_tailscale_peers_are_local_only_at_the_vpn_address(monkeypatch):
    from engine.core.platform import network

    monkeypatch.setattr(network, "vpn_interface_addresses", lambda: {"tailscale0": ["100.101.1.2"]})
    try:
        assert network.is_local_network("100.64.5.5", "100.101.1.2")             # a tailnet peer at our VPN address
        assert not network.is_local_network("100.64.5.5", "192.168.1.10")        # same range on another interface (CGNAT)
        assert not network.is_local_network("100.64.5.5")                        # unknown arrival address
        assert not network.is_local_network("8.8.8.8", "100.101.1.2")            # the Internet: never
        assert network.is_local_network("192.168.1.7")                           # LAN as before
        network.configure_vpn_access(False)
        assert not network.is_local_network("100.64.5.5", "100.101.1.2")
    finally:
        network.configure_vpn_access(True)
    monkeypatch.setattr(network, "vpn_interface_addresses", lambda: {})
    assert not network.is_local_network("100.64.5.5", "100.101.1.2")             # no VPN interface: refused


def test_vpn_peer_still_signs_in_and_has_no_computer_access(isolated_settings, monkeypatch):
    from engine.security.auth.access_policy import Access, gate_problem
    from engine.core.platform import network

    monkeypatch.setattr(network, "vpn_interface_addresses", lambda: {"tailscale0": ["100.101.1.2"]})
    connection = SimpleNamespace(client=SimpleNamespace(host="100.70.0.9"), scope={"server": ("100.101.1.2", 8780), "method": "GET"},
                                 url=SimpleNamespace(path="/api/conversations"))
    assert gate_problem(connection, lambda: None)[0] == 401                      # must sign in
    assert gate_problem(connection, lambda: {"id": "u1"}) is None
    connection.scope["server"] = ("203.0.113.5", 8780)
    assert gate_problem(connection, lambda: {"id": "u1"})[0] == 403
    assert Access(user={"id": "u1", "role": "user"}, local=False).restricted     # network user: no computer access
