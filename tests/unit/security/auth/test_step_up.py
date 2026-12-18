"""
Recent sign-in for sensitive administration (SR26-06, settings.auth.step_up; engine/api/dependencies.py
recent_sign_in, user_store.recently_verified / mark_verified, POST /api/auth/verify): an account signed in from the
network more than 10 minutes ago is refused BEFORE the change and passes after its password again; a revoked
session is refused; the owner at this computer is never asked; ordinary use and the chat never are.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
PASSWORD = "a quiet lantern over seven hills"
OTHER = "a different long passphrase"


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def _sign_in(app, username, password=PASSWORD, address=LAN):
    client = TestClient(app, client=address)
    body = client.post("/api/auth/login", json={"username": username, "password": password}).json()
    return client, {"Authorization": f"Bearer {body['token']}"}, body["token"]


def _age(app, token, minutes, column="created_at"):
    from engine.security.auth.user_store import _token_hash

    moment = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    with app.state.services.database.transaction() as conn:
        conn.execute(f"UPDATE sessions SET {column} = ? WHERE token_hash = ?", (moment, _token_hash(token)))


def _accounts(app):
    return {user["username"] for user in app.state.services.users.list_users()}


def _admin(app):
    local = TestClient(app, client=LOCAL)
    assert local.post("/api/auth/register", json={"username": "padrone", "password": PASSWORD}).json()["user"]["role"] == "admin"
    return local


def test_a_stale_network_session_is_refused_before_the_change_and_passes_after_the_password(app):
    _admin(app)
    lan, headers, token = _sign_in(app, "padrone")
    assert lan.post("/api/auth/users", json={"username": "fresh1", "password": OTHER}, headers=headers).status_code == 200
    _age(app, token, 20)
    refused = lan.post("/api/auth/users", json={"username": "anna", "password": OTHER}, headers=headers)
    assert refused.status_code == 403 and refused.headers["x-carlegid-step-up"] == "required"
    assert "recent sign-in" in refused.json()["detail"] and "anna" not in _accounts(app)
    # Ordinary use goes on with no dialog
    assert lan.post("/api/conversations", json={}, headers=headers).status_code == 200
    assert lan.get("/api/auth/users", headers=headers).status_code == 200
    # The password again: wrong, then right
    assert lan.post("/api/auth/verify", json={"password": "not it at all"}, headers=headers).status_code == 400
    verified = lan.post("/api/auth/verify", json={"password": PASSWORD}, headers=headers)
    assert verified.status_code == 200 and verified.json()["verified"] is True
    assert lan.post("/api/auth/users", json={"username": "anna", "password": OTHER}, headers=headers).status_code == 200
    _age(app, token, 11, column="verified_at")                     # the check expires too
    assert lan.delete(f"/api/auth/users/{app.state.services.users.find_by_username('anna')['id']}",
                      headers=headers).status_code == 403
    assert "anna" in _accounts(app)


def test_a_revoked_session_is_refused_before_the_change(app):
    _admin(app)
    lan, headers, token = _sign_in(app, "padrone")
    app.state.services.users.delete_session(token)
    assert lan.post("/api/auth/users", json={"username": "anna", "password": OTHER}, headers=headers).status_code == 401
    assert lan.post("/api/auth/verify", json={"password": PASSWORD}, headers=headers).status_code == 401
    assert "anna" not in _accounts(app)


def test_the_owner_at_this_computer_is_never_asked(app):
    local = _admin(app)
    assert local.post("/api/auth/users", json={"username": "anna", "password": OTHER}).status_code == 200
    _, headers, token = _sign_in(app, "padrone", address=LOCAL)     # signed in at this computer, long ago
    _age(app, token, 120)
    assert local.post("/api/auth/users", json={"username": "bruno", "password": OTHER}, headers=headers).status_code == 200


def test_the_switch_off_is_the_rollback(app):
    _admin(app)
    lan, headers, token = _sign_in(app, "padrone")
    _age(app, token, 60)
    app.state.services.settings.auth.step_up = False
    try:
        assert lan.post("/api/auth/users", json={"username": "anna", "password": OTHER}, headers=headers).status_code == 200
    finally:
        app.state.services.settings.auth.step_up = True


def test_a_network_users_api_key_needs_a_recent_sign_in_too(app):
    _admin(app)
    lan = TestClient(app, client=LAN)
    assert lan.post("/api/auth/register", json={"username": "luca", "password": OTHER}).json()["user"]["role"] == "user"
    _, headers, token = _sign_in(app, "luca", OTHER)
    assert lan.post("/api/api-keys", json={"name": "fresh"}, headers=headers).status_code == 200
    _age(app, token, 30)
    assert lan.post("/api/api-keys", json={"name": "late"}, headers=headers).status_code == 403
    assert lan.get("/api/api-keys", headers=headers).status_code == 200             # reading needs nothing
    lan.post("/api/auth/verify", json={"password": OTHER}, headers=headers)
    assert lan.post("/api/api-keys", json={"name": "late"}, headers=headers).status_code == 200


def test_recently_verified_counts_from_the_sign_in_or_the_last_check(tmp_path):
    from engine.security.auth.user_store import STEP_UP_WINDOW, UserStore
    from engine.storage.database import Database

    database = Database(tmp_path / "db.sqlite3")
    try:
        store = UserStore(database)
        user = store.register("alice", PASSWORD)
        token = store.create_session(user["id"])
        now = datetime.now(timezone.utc)
        assert store.recently_verified(token) and store.recently_verified(token, now + STEP_UP_WINDOW / 2)
        assert not store.recently_verified(token, now + STEP_UP_WINDOW + timedelta(seconds=5))
        until = store.mark_verified(token)
        assert datetime.fromisoformat(until) - datetime.now(timezone.utc) <= STEP_UP_WINDOW
        assert not store.recently_verified(None) and not store.recently_verified("no such token")
        assert store.mark_verified("no such token") is None
    finally:
        database.close()


PROTECTED = {
    ("POST", "/api/auth/users"), ("PATCH", "/api/auth/users/{user_id}"), ("DELETE", "/api/auth/users/{user_id}"),
    ("PATCH", "/api/admin/people/{user_id}"), ("POST", "/api/groups"), ("PUT", "/api/groups/{group_id}"),
    ("DELETE", "/api/groups/{group_id}"), ("POST", "/api/invites"), ("POST", "/api/api-keys"),
    ("POST", "/api/webhooks"), ("POST", "/api/webhooks/{endpoint_id}/rotate"), ("POST", "/api/scim/token"),
    ("POST", "/api/connectors/openapi"), ("PUT", "/api/connectors/{name}/secret"),
    ("DELETE", "/api/connectors/{name}/secret"), ("POST", "/api/connectors/{name}/oauth/start"),
    ("PUT", "/api/models/providers/{name}"), ("DELETE", "/api/models/providers/{name}/key"),
    ("PUT", "/api/integrations/telegram/token"), ("DELETE", "/api/integrations/telegram/token"),
    ("PUT", "/api/homeassistant/token"), ("DELETE", "/api/homeassistant/token"),
    ("PUT", "/api/channels/{name}/config"), ("DELETE", "/api/channels/{name}/config"),
    ("PUT", "/api/sso/{section}"), ("POST", "/api/email/oauth/start"), ("DELETE", "/api/email/oauth"),
    ("POST", "/api/mcp/servers/custom"), ("POST", "/api/mcp/oauth/{name}/start"), ("DELETE", "/api/mcp/oauth/{name}"),
    ("PUT", "/api/model-hub/token"), ("DELETE", "/api/model-hub/token"),
    ("PUT", "/api/secrets/sealing"), ("POST", "/api/backups"), ("POST", "/api/backups/{name}/restore"),
}


def test_exactly_the_sensitive_settings_routes_ask_and_no_chat_route_does():
    from importlib import import_module

    from fastapi.routing import APIRoute

    from engine.api.dependencies import recent_sign_in
    from engine.app import features

    def asks(route):
        stack = list(route.dependant.dependencies)
        while stack:
            dependant = stack.pop()
            if dependant.call is recent_sign_in:
                return True
            stack.extend(dependant.dependencies)
        return False

    found = set()
    for _feature, spec in features.ROUTERS:
        module, attribute = spec.split(":")
        for route in getattr(import_module(module), attribute).routes:
            if isinstance(route, APIRoute) and asks(route):
                found |= {(method, route.path) for method in route.methods}
    assert found == PROTECTED, (sorted(PROTECTED - found), sorted(found - PROTECTED))
    assert not any(path.startswith(("/api/chat", "/api/conversations", "/v1")) for _, path in found)
