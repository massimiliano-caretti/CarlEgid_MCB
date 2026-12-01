"""
OAuth sign-in of `carlegid mcp-serve --http` (MCPP-C4): the CLI's public endpoints (integrations/cli/carlegid_cli/
mcp_oauth_server.py, wired in mcp_http.py) in-process on a free port, relaying to the engine's real authorization
server (engine/integrations/mcp_authorization.py) through a double of the owner-only routes; the MCP tools come from
the engine double of tests/support/mcp_serve_double.py.

The official SDK client (skipped without `mcp`) discovers everything from a 401 (RFC 9728 -> RFC 8414), registers
(RFC 7591), sends the owner to the approval page, exchanges the code with PKCE and uses /mcp; a mcp:read grant gets the
read-only tools only. Negative cases: a token for another resource (audience), an expired, revoked or forged token, the
form rules of /token, a bad client at /authorize (a page, never a redirect), a foreign Host, OAuth off, a network
address without https; API keys keep working beside OAuth.
"""

from __future__ import annotations

import http.client
import io
import json
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_ROOT / "integrations" / "cli"), str(PROJECT_ROOT / "tests" / "support")]

import mcp_serve_double  # noqa: E402
from carlegid_cli import mcp_http  # noqa: E402
from carlegid_cli.mcp_oauth_server import OAuthEndpoints, single_params  # noqa: E402
from engine.integrations.mcp_authorization import McpAuthorization, OAuthProblem, s256  # noqa: E402

APPROVE = "http://127.0.0.1:8781/?mcp_approve="
REDIRECT = "http://127.0.0.1:43210/callback"
VERIFIER = "z" * 60
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


class Recording(mcp_serve_double.EngineDouble):
    def __init__(self):
        super().__init__()
        self.paths: list[str] = []

    def get(self, path):
        self.paths.append(path)
        return super().get(path)


class EngineOAuth:
    """The owner-only routes /api/mcp-serve/oauth/* as the engine answers them (engine/api/routes/.../mcp_serve.py)."""

    def __init__(self, store: McpAuthorization):
        self.store = store

    def post(self, path, body):
        name = path.rsplit("/", 1)[1]
        try:
            if name == "register":
                return {"status": 201, "body": self.store.register(body["metadata"])}
            if name == "authorize":
                return {"status": 302, "location": APPROVE + self.store.begin(body["params"], body["resource"])}
            if name == "token":
                return {"status": 200, "body": self.store.token(body["form"])}
            if name == "revoke":
                self.store.revoke(body["token"], body["client_id"])
                return {"status": 200, "body": {}}
            if name == "introspect":
                return self.store.introspect(body["token"])
        except OAuthProblem as problem:
            if problem.redirect:
                return {"status": 302, "location": problem.redirect}
            return {"status": problem.status, "body": problem.body()}
        raise AssertionError(path)


def _key(key):
    if key == "gk_full":
        return mcp_http.KeyInfo("k-full", False)
    raise mcp_http.HttpError(401, "Invalid API key")


@pytest.fixture
def served(tmp_path):
    engine, store = Recording(), McpAuthorization(tmp_path / "mcp_authorization.json")
    transport = mcp_http.Transport(lambda: engine, str(PROJECT_ROOT), _key, port=0, err=io.StringIO(),
                                   permission_timeout=10, oauth=OAuthEndpoints(EngineOAuth(store)))
    server = mcp_http.make_server(transport, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield transport, f"http://127.0.0.1:{server.server_address[1]}", engine, store
    server.shutdown()
    server.server_close()
    transport.close_all()


def _http(base, method, path, body=None, **headers):
    """One request, redirects NOT followed: (status, headers, text)."""
    parts = urlsplit(base)
    connection = http.client.HTTPConnection(parts.netloc, timeout=10)
    data = body.encode() if isinstance(body, str) else (json.dumps(body).encode() if body is not None else None)
    sent = {name.replace("_", "-"): value for name, value in headers.items()}
    if data is not None:
        sent.setdefault("Content-Type", "application/json")
    connection.request(method, path, body=data, headers=sent)
    response = connection.getresponse()
    answer = response.status, {k.lower(): v for k, v in response.getheaders()}, response.read().decode()
    connection.close()
    return answer


def _form(base, path, form, **headers):
    return _http(base, "POST", path, urlencode(form), Content_Type="application/x-www-form-urlencoded", **headers)


def _registered(base):
    status, _, body = _http(base, "POST", "/register", {"client_name": "Raw", "redirect_uris": [REDIRECT]})
    assert status == 201, body
    return json.loads(body)["client_id"]


def _signed_in(base, store, scope="mcp:full", resource=None):
    client_id = _registered(base)
    query = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "state": "abc",
             "code_challenge": s256(VERIFIER), "code_challenge_method": "S256", "scope": scope,
             "resource": resource or base + "/mcp"}
    status, headers, _ = _http(base, "GET", "/authorize?" + urlencode(query))
    assert status == 302 and headers["location"].startswith(APPROVE)
    request_id = parse_qs(urlsplit(headers["location"]).query)["mcp_approve"][0]
    code = parse_qs(urlsplit(store.decide(request_id, True, scope, 30)).query)["code"][0]      # the owner
    status, headers, body = _form(base, "/token", {"grant_type": "authorization_code", "code": code,
                                                   "client_id": client_id, "redirect_uri": REDIRECT,
                                                   "code_verifier": VERIFIER, "resource": base + "/mcp"})
    assert status == 200 and headers["cache-control"] == "no-store", body
    return client_id, json.loads(body)


# --------------------------------------------------------------------------- the official SDK client

@pytest.mark.parametrize("scope, read_only", [("mcp:full", False), ("mcp:read", True)])
def test_the_sdk_client_signs_in_with_the_owners_approval(served, scope, read_only):
    anyio = pytest.importorskip("anyio")
    httpx2 = pytest.importorskip("httpx2")
    pytest.importorskip("mcp.client.auth")
    from mcp import ClientSession
    from mcp.client.auth import OAuthClientProvider
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata

    transport, base, engine, store = served
    seen: dict = {}

    class Memory:
        tokens = client = None

        async def get_tokens(self):
            return self.tokens

        async def set_tokens(self, tokens):
            self.tokens = tokens

        async def get_client_info(self):
            return self.client

        async def set_client_info(self, client):
            self.client = client

    async def browser(url):                                    # the owner's browser opens /authorize ...
        status, headers, _ = _http(base, "GET", url[len(base):])
        assert status == 302
        request_id = parse_qs(urlsplit(headers["location"]).query)["mcp_approve"][0]
        seen["view"] = store.view(request_id)
        seen["redirect"] = store.decide(request_id, True, scope, 30)     # ... and approves in CarlEgid

    async def callback():
        query = parse_qs(urlsplit(seen["redirect"]).query)
        return AuthorizationCodeResult(code=query["code"][0], state=query["state"][0])

    storage = Memory()
    provider = OAuthClientProvider(base + "/mcp", OAuthClientMetadata(client_name="SDK", redirect_uris=[REDIRECT]),
                                   storage, browser, callback)

    async def scenario():
        async with httpx2.AsyncClient(auth=provider) as client:
            async with streamable_http_client(base + "/mcp", http_client=client) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    names = {tool.name for tool in (await session.list_tools()).tools}
                    assert "echo" in names
                    assert (await session.call_tool("echo", {"text": "signed in"})).content[0].text == "signed in"

    anyio.run(scenario)
    assert seen["view"]["client_name"] == "SDK" and set(seen["view"]["scopes_requested"]) == {"mcp:read", "mcp:full"}
    assert storage.tokens.access_token.startswith("gat_") and storage.tokens.scope == scope
    assert ("/api/mcp-serve/tools?read_only=true" in engine.paths) is read_only
    [grant] = store.listed()
    assert grant["resource"] == base + "/mcp"


def test_the_cli_relays_to_the_real_engine_routes(isolated_settings):
    """The CLI's endpoints in front of the real engine application (create_app, its owner-only routes, the network
    gate), the owner's answer through the route the interface calls: the relay contract end to end."""
    from fastapi.testclient import TestClient

    from carlegid_cli.client import EngineError
    from engine.main import create_app

    class Engine:                                         # carlegid_cli.client.EngineClient's post, over TestClient
        def __init__(self, client):
            self.client = client

        def post(self, path, body):
            answer = self.client.post(path, json=body)
            if answer.status_code >= 400:
                raise EngineError(answer.status_code, answer.text)
            return answer.json()

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as owner:
        owner.app.state.services.settings.integrations["mcp_serve"] = {"http": True, "http_oauth": True}
        transport = mcp_http.Transport(lambda: Recording(), str(PROJECT_ROOT), _key, port=0, err=io.StringIO(),
                                       permission_timeout=10, oauth=OAuthEndpoints(Engine(owner)))
        server = mcp_http.make_server(transport, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            client_id = _registered(base)
            query = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "state": "abc",
                     "code_challenge": s256(VERIFIER), "code_challenge_method": "S256", "scope": "mcp:read"}
            status, headers, _ = _http(base, "GET", "/authorize?" + urlencode(query))
            assert status == 302 and headers["location"].startswith("http://127.0.0.1:8781/?mcp_approve=")
            request_id = parse_qs(urlsplit(headers["location"]).query)["mcp_approve"][0]
            assert owner.get(f"/api/mcp-serve/oauth/requests/{request_id}").json()["client_name"] == "Raw"
            redirect = owner.post(f"/api/mcp-serve/oauth/requests/{request_id}",
                                  json={"approve": True, "scope": "mcp:read", "days": 1}).json()["redirect"]
            code = parse_qs(urlsplit(redirect).query)["code"][0]
            status, _, body = _form(base, "/token", {"grant_type": "authorization_code", "code": code,
                                                     "client_id": client_id, "redirect_uri": REDIRECT,
                                                     "code_verifier": VERIFIER})
            tokens = json.loads(body)
            assert status == 200 and tokens["scope"] == "mcp:read" and tokens["expires_in"] == 900
            assert _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['access_token']}")[0] == 200
            status, _, body = _form(base, "/token", {"grant_type": "authorization_code", "code": code,
                                                     "client_id": client_id, "redirect_uri": REDIRECT,
                                                     "code_verifier": VERIFIER})
            assert status == 400 and json.loads(body)["error"] == "invalid_grant"         # used twice: revoked
            transport._keys.clear()
            assert _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['access_token']}")[0] == 401
            status, headers, _ = _http(base, "GET", "/authorize?client_id=gcl_nobody&response_type=code")
            assert status == 400 and "location" not in headers
        finally:
            server.shutdown()
            server.server_close()
            transport.close_all()


# --------------------------------------------------------------------------- metadata and the 401

def test_the_metadata_documents(served):
    _, base, _, _ = served
    host = urlsplit(base).netloc
    for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
        status, _, body = _http(base, "GET", path)
        assert status == 200
        assert json.loads(body) == {"resource": base + "/mcp", "authorization_servers": [base],
                                    "scopes_supported": ["mcp:read", "mcp:full"], "bearer_methods_supported": ["header"],
                                    "resource_name": "CarlEgid"}
    local = "localhost:" + host.split(":")[1]
    status, _, body = _http(base, "GET", "/.well-known/oauth-protected-resource/mcp", Host=local)
    assert json.loads(body)["resource"] == f"http://{local}/mcp"        # as the client named it
    status, _, body = _http(base, "GET", "/.well-known/oauth-authorization-server")
    meta = json.loads(body)
    assert meta["issuer"] == base and meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["token_endpoint_auth_methods_supported"] == ["none"] and meta["registration_endpoint"] == base + "/register"
    assert meta["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert _http(base, "GET", "/.well-known/openid-configuration")[0] == 404
    assert _http(base, "GET", "/.well-known/oauth-protected-resource", Host="evil.example")[0] == 403


def test_the_401_names_the_metadata(served):
    _, base, _, _ = served
    status, headers, _ = _http(base, "POST", "/mcp", INIT)
    assert status == 401
    assert headers["www-authenticate"] == (f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'
                                           ', scope="mcp:read mcp:full"')
    status, headers, _ = _http(base, "POST", "/mcp", INIT, Authorization="Bearer gat_forged")
    assert status == 401 and headers["www-authenticate"].startswith('Bearer error="invalid_token"')


# --------------------------------------------------------------------------- tokens at /mcp

def test_a_token_opens_mcp_and_api_keys_still_work(served):
    _, base, _, store = served
    _, tokens = _signed_in(base, store)
    assert _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['access_token']}")[0] == 200
    assert _http(base, "POST", "/mcp", INIT, Authorization="Bearer gk_full")[0] == 200
    assert _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['refresh_token']}")[0] == 401


def test_a_token_for_another_resource_is_refused(served):
    _, base, _, store = served
    client_id = _registered(base)
    request_id = store.begin({"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
                              "code_challenge": s256(VERIFIER), "code_challenge_method": "S256"},
                             "http://127.0.0.1:1/mcp")                  # another server's audience
    code = parse_qs(urlsplit(store.decide(request_id, True, "mcp:full", 30)).query)["code"][0]
    tokens = store.token({"grant_type": "authorization_code", "code": code, "client_id": client_id,
                          "redirect_uri": REDIRECT, "code_verifier": VERIFIER})
    status, headers, body = _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['access_token']}")
    assert status == 401 and "another resource" in body and "invalid_token" in headers["www-authenticate"]


def test_a_revoked_or_expired_token_is_refused(served):
    transport, base, _, store = served
    client_id, tokens = _signed_in(base, store)
    authorization = f"Bearer {tokens['access_token']}"
    assert _http(base, "POST", "/mcp", INIT, Authorization=authorization)[0] == 200
    assert _form(base, "/revoke", {"token": tokens["refresh_token"], "client_id": client_id})[0] == 200
    transport._keys.clear()                                            # past the 15 s the check is remembered
    assert _http(base, "POST", "/mcp", INIT, Authorization=authorization)[0] == 401
    _, tokens = _signed_in(base, store)
    store.clock = lambda: 4_000_000_000.0                               # far in the future
    transport._keys.clear()
    assert _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['access_token']}")[0] == 401


def test_a_remembered_token_never_outlives_its_expiry(served):
    transport, base, _, store = served
    _, tokens = _signed_in(base, store)
    _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['access_token']}")
    [(deadline, info)] = transport._keys.values()
    assert info.key_id.startswith("oauth:gr_") and info.read_only is False
    import time
    assert deadline - time.monotonic() <= mcp_http.KEY_TTL_S


def test_refresh_through_the_endpoint_rotates(served):
    _, base, _, store = served
    client_id, tokens = _signed_in(base, store, "mcp:read")
    status, _, body = _form(base, "/token", {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                             "client_id": client_id})
    fresh = json.loads(body)
    assert status == 200 and fresh["refresh_token"] != tokens["refresh_token"] and fresh["scope"] == "mcp:read"
    status, _, body = _form(base, "/token", {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                             "client_id": client_id})
    assert status == 400 and json.loads(body)["error"] == "invalid_grant"
    assert _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {fresh['access_token']}")[0] == 401


def test_a_narrowed_token_never_continues_a_full_session(served):
    _, base, engine, store = served
    client_id, tokens = _signed_in(base, store, "mcp:full")
    status, headers, _ = _http(base, "POST", "/mcp", INIT, Authorization=f"Bearer {tokens['access_token']}")
    session = headers["mcp-session-id"]
    status, _, body = _form(base, "/token", {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                             "client_id": client_id, "scope": "mcp:read"})
    narrowed = json.loads(body)
    assert status == 200 and narrowed["scope"] == "mcp:read"
    ping = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
    assert _http(base, "POST", "/mcp", ping, Authorization=f"Bearer {narrowed['access_token']}",
                 Mcp_Session_Id=session)[0] == 404
    assert _http(base, "POST", "/mcp", ping, Authorization=f"Bearer {tokens['access_token']}",
                 Mcp_Session_Id=session)[0] == 200


# --------------------------------------------------------------------------- the endpoints' own rules

def test_the_token_endpoint_rules(served):
    _, base, _, store = served
    client_id = _registered(base)
    status, _, body = _http(base, "POST", "/token", {"grant_type": "authorization_code"})       # JSON: refused
    assert status == 400 and json.loads(body)["error"] == "invalid_request"
    status, _, body = _http(base, "POST", "/token", "grant_type=refresh_token&grant_type=authorization_code",
                            Content_Type="application/x-www-form-urlencoded")
    assert status == 400 and "more than once" in json.loads(body)["error_description"]
    status, _, body = _form(base, "/token", {"grant_type": "authorization_code", "client_id": client_id,
                                             "resource": "http://127.0.0.1:1/mcp"})
    assert status == 400 and json.loads(body)["error"] == "invalid_target"
    status, _, body = _form(base, "/token", {"grant_type": "password", "client_id": client_id})
    assert status == 400 and json.loads(body)["error"] == "unsupported_grant_type"
    status, _, body = _form(base, "/token", {"grant_type": "authorization_code", "client_id": "gcl_nobody"})
    assert status == 401 and json.loads(body)["error"] == "invalid_client"
    assert _form(base, "/revoke", {"client_id": client_id})[0] == 400                  # no token
    big = http.client.HTTPConnection(urlsplit(base).netloc, timeout=10)
    big.putrequest("POST", "/token")
    big.putheader("Content-Type", "application/x-www-form-urlencoded")
    big.putheader("Content-Length", str(10 ** 6))
    big.endheaders()
    assert big.getresponse().status == 413
    big.close()


def test_basic_client_authentication_of_a_public_client(served):
    import base64

    _, base, _, store = served
    client_id = _registered(base)
    header = "Basic " + base64.b64encode(f"{client_id}:".encode()).decode()
    status, _, body = _form(base, "/token", {"grant_type": "authorization_code", "code": "gac_x"}, Authorization=header)
    assert status == 400 and json.loads(body)["error"] == "invalid_grant"            # the client was recognised
    status, _, _ = _form(base, "/token", {"grant_type": "authorization_code", "client_id": "gcl_other"},
                         Authorization=header)
    assert status == 400


def test_authorize_errors_are_pages_or_go_back_to_the_client(served):
    _, base, _, _ = served
    status, headers, body = _http(base, "GET", "/authorize?client_id=gcl_unknown&response_type=code")
    assert status == 400 and "location" not in headers and "text/html" in headers["content-type"]
    assert headers["x-frame-options"] == "DENY" and "default-src 'none'" in headers["content-security-policy"]
    status, headers, body = _http(base, "GET", "/authorize?client_id=<script>&client_id=b")
    assert status == 400 and "<script>" not in body                         # escaped, and twice is refused
    client_id = _registered(base)
    status, headers, _ = _http(base, "GET", "/authorize?" + urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "state": "q",
        "code_challenge": s256(VERIFIER), "code_challenge_method": "S256", "resource": "http://127.0.0.1:1/mcp"}))
    assert status == 302 and headers["location"].startswith(REDIRECT) and "error=invalid_target" in headers["location"]
    assert _http(base, "GET", "/authorize", Host="evil.example:80")[0] == 403
    assert _http(base, "POST", "/register", {"redirect_uris": [REDIRECT]}, Origin="http://evil.example")[0] == 403


def test_single_params_refuses_repeats():
    assert single_params("a=1&b=") == {"a": "1", "b": ""}
    with pytest.raises(ValueError):
        single_params("a=1&a=2")


# --------------------------------------------------------------------------- off, and starting it

def test_with_oauth_off_nothing_of_it_answers(tmp_path):
    transport = mcp_http.Transport(lambda: Recording(), str(PROJECT_ROOT), _key, port=0, err=io.StringIO())
    server = mcp_http.make_server(transport, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert _http(base, "GET", "/.well-known/oauth-protected-resource")[0] == 404
        assert _form(base, "/token", {"grant_type": "refresh_token"})[0] == 404
        status, headers, _ = _http(base, "POST", "/mcp", INIT)
        assert status == 401 and headers["www-authenticate"] == 'Bearer realm="carlegid-mcp"'
    finally:
        server.shutdown()
        server.server_close()


class StartEngine:
    def __init__(self, http):
        self.http = http

    def get(self, path):
        return {"tools": [], "http": self.http}


def test_oauth_on_a_network_address_needs_https(monkeypatch):
    monkeypatch.setattr(mcp_http, "EngineClient", lambda url, token=None: StartEngine(
        {"enabled": True, "allow_network": True, "oauth": True, "public_url": "http://carlegid.lan:8789"}))
    err = io.StringIO()
    assert mcp_http.run_http("http://127.0.0.1:8780", "t", str(PROJECT_ROOT), "192.168.1.20:8789", err=err) == 2
    assert "needs integrations.mcp_serve.http_public_url: https://" in err.getvalue()


def test_a_public_url_is_the_only_audience():
    oauth = OAuthEndpoints(None, "https://carlegid.example:8443/")
    transport = mcp_http.Transport(lambda: None, str(PROJECT_ROOT), _key, port=8789, err=io.StringIO(), oauth=oauth)
    assert transport.resources() == {"https://carlegid.example:8443/mcp"}
    assert "carlegid.example:8443" in transport.hosts
    assert oauth.protected_resource("127.0.0.1:8789")["authorization_servers"] == ["https://carlegid.example:8443"]
