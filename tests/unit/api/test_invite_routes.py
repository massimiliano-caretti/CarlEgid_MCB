"""
UNS-22: invite codes and the phone set-up through the API (engine/api/routes/system/invites.py, auth.py register):

  - only the owner makes, lists and revokes codes; a network user gets 403 on every /api/invites route;
  - an invite can NEVER make an admin: no role field is accepted, and every account made with a code is a user,
    from the network and from this computer, also when no admin exists yet (the first-account rule);
  - with registration_invites a network sign-up needs a valid code (this computer is not affected); a wrong code is
    refused, audited and rate limited per address; a used-up, revoked or expired code is refused; a name already
    taken gives the use back; with remote_registration off a code does not open registration;
  - invites ship on (the tests' settings turn them off: tests/conftest.py); off, a network sign-up needs no code;
  - the QR codes carry the LAN address (+ the code), drawn locally; the page shows the certificate fingerprints;
  - the mode switch writes config/settings.local.yaml (old copy kept) and applies at once.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
OTHER = ("192.168.1.51", 50002)


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


@pytest.fixture()
def server(app):
    return app.state.services.settings.server


def _sign_up(client, username, code=None, **extra):
    body = {"username": username, "password": "segreta123-test-passphrase", **extra}
    if code is not None:
        body["invite_code"] = code
    return client.post("/api/auth/register", json=body)


def _new_code(local, **body):
    response = local.post("/api/invites", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_default_keeps_todays_sign_up_and_a_code_is_optional(app):
    lan = TestClient(app, client=LAN)
    assert _sign_up(lan, "senza_codice").status_code == 200
    assert lan.get("/api/config").json()["access"]["invite_required"] is False
    code = _new_code(TestClient(app, client=LOCAL))["code"]
    joined = _sign_up(lan, "con_codice", code)
    assert joined.status_code == 200 and joined.json()["user"]["role"] == "user"


def test_an_invite_never_makes_an_admin(app):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    assert local.post("/api/invites", json={"role": "admin"}).status_code == 422          # no role field at all
    assert local.post("/api/invites", json={"max_uses": 3, "admin": True}).status_code == 422
    created = _new_code(local, max_uses=3)
    assert "role" not in created["invite"]
    services = app.state.services
    assert services.users.admin_count() == 0
    # at this computer, with no admin yet: without a code the first account would be the admin; with one it is not
    at_this_computer = _sign_up(local, "locale_invitato", created["code"], role="admin")
    assert at_this_computer.status_code == 200 and at_this_computer.json()["user"]["role"] == "user"
    from_network = _sign_up(lan, "rete_invitato", created["code"], role="admin")
    assert from_network.json()["user"]["role"] == "user"
    assert services.users.admin_count() == 0
    assert {u["role"] for u in services.users.list_users()} == {"user"}
    member = {"Authorization": f"Bearer {from_network.json()['token']}"}
    assert lan.get("/api/invites", headers=member).status_code == 403                    # still no management


def test_invite_only_from_the_network(app, server):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    server.registration_invites = True
    assert lan.get("/api/config").json()["access"]["invite_required"] is True
    assert local.get("/api/config").json()["access"]["invite_required"] is False
    refused = _sign_up(lan, "nessun_codice")
    assert refused.status_code == 403 and refused.json()["detail_key"].startswith("An invite code")
    assert _sign_up(local, "padrone").json()["user"]["role"] == "admin"                  # this computer: as before
    created = _new_code(local)
    assert _sign_up(lan, "invitato", created["code"].lower()).status_code == 200
    assert _sign_up(lan, "secondo", created["code"]).status_code == 403                  # single use
    page = local.get("/api/invites").json()
    assert page["mode"] == "invite" and page["invites"][0]["state"] == "used"
    assert [j["username"] for j in page["invites"][0]["joined"]] == ["invitato"]
    assert [e["event"] for e in page["events"]][:3] == ["refused", "redeem", "create"]


def test_wrong_codes_are_rate_limited_per_address(app, server):
    lan, other = TestClient(app, client=LAN), TestClient(app, client=OTHER)
    server.registration_invites = True
    codes = [_sign_up(lan, f"tentativo{i}", "AAAA-BBBB-CCCC-DDDD").status_code for i in range(9)]
    assert codes == [403] * 8 + [429]
    good = _new_code(TestClient(app, client=LOCAL))["code"]
    assert _sign_up(lan, "dopo", good).status_code == 429                                # this address waits
    assert _sign_up(other, "altro_indirizzo", good).status_code == 200


def test_revoked_closed_and_taken_names(app, server):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    created = _new_code(local, max_uses=2, note="family")
    _sign_up(lan, "gia_preso")
    taken = _sign_up(lan, "gia_preso", created["code"])
    assert taken.status_code == 400
    assert local.get("/api/invites").json()["invites"][0]["uses"] == 0                   # the use was given back
    server.remote_registration = False
    assert _sign_up(lan, "chiuso", created["code"]).status_code == 403                   # closed: codes too
    server.remote_registration = True
    revoked = local.post(f"/api/invites/{created['invite']['id']}/revoke").json()["invite"]
    assert revoked["state"] == "revoked"
    assert _sign_up(lan, "dopo_revoca", created["code"]).status_code == 403
    assert local.post(f"/api/invites/{'0' * 32}/revoke").status_code == 404


def test_network_users_cannot_manage_invites(app):
    lan = TestClient(app, client=LAN)
    member = {"Authorization": f"Bearer {_sign_up(lan, 'utente_rete').json()['token']}"}
    for method, path, body in [("get", "/api/invites", None), ("post", "/api/invites", {}),
                               ("post", "/api/invites/qr", {}), ("put", "/api/invites/mode", {"mode": "open"}),
                               ("post", f"/api/invites/{'0' * 32}/revoke", None)]:
        kwargs = {"headers": member, **({"json": body} if body is not None else {})}
        assert getattr(lan, method)(path, **kwargs).status_code == 403, path


def test_the_qr_codes_carry_the_lan_address_and_the_code(app, server, monkeypatch):
    import engine.api.routes.system.system as system_routes

    local = TestClient(app, client=LOCAL)
    assert _new_code(local)["links"] == []                                               # LAN access off: no address
    server.lan_access = True
    monkeypatch.setattr(system_routes, "lan_ipv4_addresses", lambda: ["192.168.1.10"])
    created = _new_code(local)
    [link] = created["links"]
    assert link["address"] == f"https://192.168.1.10:{server.interface_port}"
    assert link["url"] == f"{link['address']}/?invite={created['code']}"
    assert link["qr_svg"].startswith("<svg") and "http" not in link["qr_svg"].split(">", 1)[1]
    plain = local.post("/api/invites/qr", json={}).json()["links"][0]
    assert plain["url"] == f"{link['address']}/" and plain["qr_svg"] != link["qr_svg"]
    lan = local.get("/api/invites").json()["lan"]
    assert lan["addresses"] == [link["address"]] and lan["https"] is True
    assert set(lan["fingerprints"]) == {"server", "authority"}


def test_the_mode_switch_is_written_and_applied_at_once(app, server):
    from engine.api.routes.system.invites import _settings_file

    local = TestClient(app, client=LOCAL)
    assert local.get("/api/invites").json()["mode"] == "open"
    page = local.put("/api/invites/mode", json={"mode": "invite"}).json()
    assert page["mode"] == "invite" and server.registration_invites is True
    text = _settings_file().read_text(encoding="utf-8")
    assert "registration_invites: true" in text and "remote_registration: true" in text
    assert local.put("/api/invites/mode", json={"mode": "closed"}).json()["mode"] == "closed"
    assert server.remote_registration is False
    assert local.put("/api/invites/mode", json={"mode": "admin"}).status_code == 400
    assert local.put("/api/invites/mode", json={"mode": "open"}).json()["mode"] == "open"
    assert [e["event"] for e in local.get("/api/invites").json()["events"]][:3] == ["mode", "mode", "mode"]


def test_invites_ship_on():
    """Launch rule (G:001.0622): an account from the network needs the owner's invite code unless the owner opens it."""
    import yaml
    from engine.core.settings.root import ServerSettings
    from pathlib import Path

    shipped = yaml.safe_load((Path(__file__).resolve().parents[3] / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert ServerSettings().registration_invites is True and shipped["server"]["registration_invites"] is True
