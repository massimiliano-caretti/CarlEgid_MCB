"""
The mail account's OAuth2 sign-in routes (engine/api/routes/integrations/mail_oauth.py, owner 2026-10-29, CN-8):

  - start: Microsoft identity platform v2.0 on the configured tenant, PKCE S256, the IMAP / SMTP / offline_access
    scopes, the login hint, the interface root as redirect address; refused for a password account;
  - complete: the fake token endpoint checks the code, the PKCE verifier and the client; the refresh record lands
    in data/secrets/email_oauth with mode 600 and no answer carries a token or the client secret; the state is
    single use, a forged state and a flow started by another account are refused, a connector route does not
    complete it;
  - sign out removes the record; network users get 403 on every route.
No network: httpx.MockTransport plays login.microsoftonline.com, a fake resolver plays DNS.
"""

from __future__ import annotations

import base64
import hashlib
import json
import stat
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from engine.integrations.channels.base import SecretStore
from engine.integrations.mcp_oauth import McpOAuthManager, TokenVault

ORIGIN = "http://127.0.0.1:8781"
PORTS = {8780, 8781}
TOKEN_URL = "https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2/v2.0/token"
CLIENT_SECRET = "client-secret-0123456789"


async def fake_resolver(host, port):
    if host != "login.microsoftonline.com":
        raise OSError("unknown host")
    return ["20.190.160.1"]


class FakeMicrosoft:
    def __init__(self):
        self.challenge = ""
        self.forms: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) != TOKEN_URL:
            return httpx.Response(404)
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        self.forms.append(form)
        expected = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
        if (form.get("grant_type") != "authorization_code" or form.get("code") != "good-code"
                or expected.decode().rstrip("=") != self.challenge or form.get("client_id") != "app-id"
                or form.get("redirect_uri") != ORIGIN + "/"):
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": "access-from-code", "refresh_token": "refresh-from-code",
                                         "expires_in": 3599, "token_type": "Bearer"})


@pytest.fixture()
def api(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        email = client.app.state.services.settings.email
        email.auth, email.oauth_provider, email.oauth_tenant = "oauth2", "microsoft", "contoso.onmicrosoft.com"
        email.username = email.address = "carlegid@contoso.onmicrosoft.com"
        yield client


@pytest.fixture()
def provider(api, tmp_path) -> FakeMicrosoft:
    fake = FakeMicrosoft()

    def factory(**options):
        return httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), **options)

    vault = TokenVault(tmp_path / "tokens.json", SecretStore(tmp_path / "keys", "k", "CARLEGID_TEST_NO_ENV"))
    api.app.state.services.mcp_oauth = McpOAuthManager(vault, http_factory=factory, resolver=fake_resolver, ports=PORTS)
    return fake


def record_path(api):
    return api.app.state.services.settings.paths.data_dir / "secrets" / "email_oauth"


def start(api, headers=None, secret=""):
    answer = api.post("/api/email/oauth/start", headers=headers or {},
                      json={"origin": ORIGIN, "client_id": "app-id", "client_secret": secret})
    assert answer.status_code == 200, answer.text
    url = answer.json()["authorization_url"]
    assert answer.json()["redirect_uri"] == ORIGIN + "/"
    return parse_qs(urlsplit(url).query), url


def test_start_asks_microsoft_for_the_mail_scopes_with_pkce(api, provider):
    assert api.get("/api/email/oauth").json()["state"] == "missing"
    query, url = start(api)
    assert url.startswith("https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2/v2.0/authorize?")
    assert query["scope"] == ["https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send "
                              "offline_access"]
    assert query["code_challenge_method"] == ["S256"] and query["response_type"] == ["code"]
    assert query["login_hint"] == ["carlegid@contoso.onmicrosoft.com"] and query["client_id"] == ["app-id"]
    assert "client_secret" not in query and len(query["state"][0]) >= 32


def test_complete_stores_the_refresh_record_mode_600_and_answers_no_secret(api, provider):
    query, _ = start(api, secret=CLIENT_SECRET)
    provider.challenge = query["code_challenge"][0]
    done = api.post("/api/email/oauth/complete", json={"state": query["state"][0], "code": "good-code"})
    assert done.status_code == 200, done.text
    assert done.json() == {"auth": "oauth2", "state": "signed_in", "provider": "microsoft", "label": "Microsoft",
                           "tenant": "contoso.onmicrosoft.com"}
    for secret in ("refresh-from-code", "access-from-code", CLIENT_SECRET):
        assert secret not in done.text and secret not in api.get("/api/email/oauth").text
    path = record_path(api)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {"provider": "microsoft", "tenant": "contoso.onmicrosoft.com",
                                            "client_id": "app-id", "client_secret": CLIENT_SECRET,
                                            "refresh_token": "refresh-from-code"}
    assert provider.forms[0]["client_secret"] == CLIENT_SECRET                         # a confidential client
    again = api.post("/api/email/oauth/complete", json={"state": query["state"][0], "code": "good-code"})
    assert again.status_code == 400                                                    # single use
    assert api.delete("/api/email/oauth").json()["state"] == "missing" and not path.exists()


def test_a_wrong_state_or_verifier_is_refused_and_nothing_stored(api, provider):
    query, _ = start(api)
    assert api.post("/api/email/oauth/complete", json={"state": "forged", "code": "good-code"}).status_code == 400
    provider.challenge = "not-the-challenge"
    refused = api.post("/api/email/oauth/complete", json={"state": query["state"][0], "code": "good-code"})
    assert refused.status_code == 400 and not record_path(api).exists()


def test_the_flow_is_bound_to_the_account_that_started_it(api, provider):
    tokens = []
    for name in ("alice", "bob"):
        body = api.post("/api/auth/register", json={"username": name, "password": "secret1234-test-passphrase"}).json()
        tokens.append({"Authorization": f"Bearer {body['token']}"})
    query, _ = start(api, headers=tokens[0])
    provider.challenge = query["code_challenge"][0]
    stolen = api.post("/api/email/oauth/complete", headers=tokens[1],
                      json={"state": query["state"][0], "code": "good-code"})
    # a second account is refused: never the owner (403), or the flow is not its own (400)
    assert stolen.status_code in (400, 403) and not record_path(api).exists()


def test_a_connector_route_does_not_complete_a_mail_flow(api, provider):
    query, _ = start(api)
    provider.challenge = query["code_challenge"][0]
    assert api.post("/api/connectors/oauth/complete",
                    json={"state": query["state"][0], "code": "good-code"}).status_code == 400
    assert not record_path(api).exists()


def test_a_password_account_has_no_sign_in(api, provider):
    api.app.state.services.settings.email.auth = "password"
    assert api.get("/api/email/oauth").json()["state"] == "password"
    answer = api.post("/api/email/oauth/start", json={"origin": ORIGIN, "client_id": "app-id"})
    assert answer.status_code == 400


def test_a_refused_client_secret_is_not_echoed(api, provider):
    answer = api.post("/api/email/oauth/start", json={"client_id": "c", "client_secret": CLIENT_SECRET})
    assert answer.status_code == 422 and CLIENT_SECRET not in answer.text
    bad = api.post("/api/email/oauth/start", json={"origin": ORIGIN, "client_id": "c\nx", "client_secret": CLIENT_SECRET})
    assert bad.status_code == 400 and CLIENT_SECRET not in bad.text


def test_network_users_cannot_sign_in_the_mail_account(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "boss", "password": "secret1234-test-passphrase"})
        member = local.post("/api/auth/register", json={"username": "member", "password": "secret1234-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {member['token']}"}
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        for method, path, body in (("get", "/api/email/oauth", None), ("delete", "/api/email/oauth", None),
                                   ("post", "/api/email/oauth/start",
                                    {"origin": "http://192.168.1.10:8781", "client_id": "c"}),
                                   ("post", "/api/email/oauth/complete", {"state": "x"})):
            answer = getattr(lan, method)(path, headers=headers, **({"json": body} if body is not None else {}))
            assert answer.status_code == 403, (path, answer.text)
