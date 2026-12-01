"""
The engine routes of the OAuth authorization server of `carlegid mcp-serve --http` (MCPP-C4,
engine/api/routes/integrations/mcp_serve.py /api/mcp-serve/oauth/*): off by default (the relayed endpoints answer 404,
the owner's decision 409), owner only (a network user is refused), and with integrations.mcp_serve.http_oauth on the
whole flow: registration, the request sent to the approval page of the interface, the owner's answer, the token,
introspection for the resource server, the owner's list of grants and its revocation.
"""

from __future__ import annotations

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

RESOURCE = "http://127.0.0.1:8789/mcp"
REDIRECT = "http://127.0.0.1:40111/callback"
VERIFIER = "k" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


def _on(client, **extra):
    client.app.state.services.settings.integrations["mcp_serve"] = {"http": True, "http_oauth": True, **extra}


def _authorize(client, client_id, scope="mcp:read"):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "state": "st",
              "code_challenge": CHALLENGE, "code_challenge_method": "S256", "scope": scope}
    return _ok(client.post("/api/mcp-serve/oauth/authorize", json={"params": params, "resource": RESOURCE}))


def test_off_by_default(isolated_settings):
    with _client() as client:
        for path, body in (("register", {"metadata": {"redirect_uris": [REDIRECT]}}),
                           ("authorize", {"params": {}, "resource": RESOURCE}), ("token", {"form": {}}),
                           ("revoke", {"token": "x"})):
            assert _ok(client.post(f"/api/mcp-serve/oauth/{path}", json=body))["status"] == 404
        assert _ok(client.post("/api/mcp-serve/oauth/introspect", json={"token": "gat_x"})) == {"active": False}
        assert client.get("/api/mcp-serve/oauth/requests/abc").status_code == 404
        assert client.post("/api/mcp-serve/oauth/requests/abc", json={"approve": True}).status_code == 409
        assert _ok(client.get("/api/mcp-serve/oauth/grants")) == {"enabled": False, "grants": []}


def test_the_whole_flow_through_the_engine(isolated_settings):
    with _client() as client:
        _on(client)
        registered = _ok(client.post("/api/mcp-serve/oauth/register",
                                     json={"metadata": {"client_name": "Editor", "redirect_uris": [REDIRECT]}}))
        assert registered["status"] == 201
        client_id = registered["body"]["client_id"]
        bad = _ok(client.post("/api/mcp-serve/oauth/register", json={"metadata": {"redirect_uris": ["http://x.org"]}}))
        assert bad["status"] == 400 and bad["body"]["error"] == "invalid_redirect_uri"

        started = _authorize(client, client_id)
        assert started["status"] == 302
        location = urlsplit(started["location"])
        assert location.netloc == "127.0.0.1:8781"                       # CarlEgid's interface on this computer
        request_id = parse_qs(location.query)["mcp_approve"][0]
        view = _ok(client.get(f"/api/mcp-serve/oauth/requests/{request_id}"))
        assert view["client_name"] == "Editor" and view["scopes_allowed"] == ["mcp:read"] and view["local"] is True
        assert client.post(f"/api/mcp-serve/oauth/requests/{request_id}",
                           json={"approve": True, "scope": "mcp:full"}).status_code == 400
        redirect = _ok(client.post(f"/api/mcp-serve/oauth/requests/{request_id}",
                                   json={"approve": True, "scope": "mcp:read", "days": 7}))["redirect"]
        assert redirect.startswith(REDIRECT)
        assert client.post(f"/api/mcp-serve/oauth/requests/{request_id}", json={"approve": True}).status_code == 404
        code = parse_qs(urlsplit(redirect).query)["code"][0]

        form = {"grant_type": "authorization_code", "code": code, "client_id": client_id, "redirect_uri": REDIRECT,
                "code_verifier": VERIFIER, "resource": RESOURCE}
        tokens = _ok(client.post("/api/mcp-serve/oauth/token", json={"form": form}))
        assert tokens["status"] == 200 and tokens["body"]["scope"] == "mcp:read"
        assert tokens["body"]["expires_in"] == 15 * 60
        again = _ok(client.post("/api/mcp-serve/oauth/token", json={"form": form}))
        assert again["status"] == 400 and again["body"]["error"] == "invalid_grant"      # used twice: revoked
        assert _ok(client.post("/api/mcp-serve/oauth/introspect",
                               json={"token": tokens["body"]["access_token"]})) == {"active": False}

        started = _authorize(client, client_id, "mcp:full")
        request_id = parse_qs(urlsplit(started["location"]).query)["mcp_approve"][0]
        redirect = _ok(client.post(f"/api/mcp-serve/oauth/requests/{request_id}",
                                   json={"approve": True, "scope": "mcp:full", "days": 30}))["redirect"]
        form["code"] = parse_qs(urlsplit(redirect).query)["code"][0]
        tokens = _ok(client.post("/api/mcp-serve/oauth/token", json={"form": form}))["body"]
        found = _ok(client.post("/api/mcp-serve/oauth/introspect", json={"token": tokens["access_token"]}))
        assert found["active"] is True and found["read_only"] is False and found["resource"] == RESOURCE

        [grant] = _ok(client.get("/api/mcp-serve/oauth/grants"))["grants"]
        assert grant["client_name"] == "Editor" and grant["scope"] == "mcp:full"
        assert _ok(client.delete(f"/api/mcp-serve/oauth/grants/{grant['id']}"))["grants"] == []
        assert client.delete(f"/api/mcp-serve/oauth/grants/{grant['id']}").status_code == 404
        assert _ok(client.post("/api/mcp-serve/oauth/introspect",
                               json={"token": tokens["access_token"]})) == {"active": False}


def test_a_denial_and_an_error_go_back_to_the_client(isolated_settings):
    with _client() as client:
        _on(client, http_approve_url="https://carlegid.home.example:8781/")
        client_id = _ok(client.post("/api/mcp-serve/oauth/register",
                                    json={"metadata": {"redirect_uris": [REDIRECT]}}))["body"]["client_id"]
        started = _authorize(client, client_id)
        assert started["location"].startswith("https://carlegid.home.example:8781/?mcp_approve=")
        request_id = parse_qs(urlsplit(started["location"]).query)["mcp_approve"][0]
        denied = _ok(client.post(f"/api/mcp-serve/oauth/requests/{request_id}", json={"approve": False}))
        assert parse_qs(urlsplit(denied["redirect"]).query)["error"] == ["access_denied"]
        plain = _ok(client.post("/api/mcp-serve/oauth/authorize", json={"params": {
            "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "code_challenge": CHALLENGE,
            "code_challenge_method": "plain"}, "resource": RESOURCE}))
        assert plain["status"] == 302 and "error=invalid_request" in plain["location"]
        unknown = _ok(client.post("/api/mcp-serve/oauth/authorize", json={"params": {"client_id": "gcl_x"},
                                                                          "resource": RESOURCE}))
        assert unknown["status"] == 400 and not unknown.get("location")


def test_only_the_owner(isolated_settings):
    with _client() as client:
        _on(client)
        lan = TestClient(client.app, client=("192.168.1.50", 50001))
        for method, path, body in (("post", "/api/mcp-serve/oauth/register", {"metadata": {}}),
                                   ("post", "/api/mcp-serve/oauth/token", {"form": {}}),
                                   ("post", "/api/mcp-serve/oauth/introspect", {"token": "gat_x"}),
                                   ("post", "/api/mcp-serve/oauth/requests/abc", {"approve": True}),
                                   ("get", "/api/mcp-serve/oauth/grants", None)):
            answer = getattr(lan, method)(path, **({"json": body} if body is not None else {}))
            assert answer.status_code in (401, 403), (path, answer.status_code)
