"""
Settings > Connectors (CN-9, owner 2026-10-29): engine/api/routes/integrations/connectors.py, connectors/saved.py,
panel.py, oauth.py, hub.apply.

  - the list: every catalogue entry by area, the secret's source (never its value), the archived MCP entries with
    the one to use instead; owner only (a network user gets 403 on every route);
  - a change is checked (no writes for a read-only entry, nothing for a planned one), applied at once (the tool is
    registered again) and kept in data/connectors.json (mode 600), read back at the next start;
  - the secret is written to data/secrets/connector_<name> with mode 600 and never sent back (answers, errors);
  - the OAuth sign-in (McpOAuthManager.start_direct): PKCE S256 verified by a fake provider, the state single-use
    and bound to the account, a wrong state refused, the refresh record stored where the connector reads it;
  - trusted reads: `permission: auto` lets the reads run without a dialog, every write still asks, and the owner's
    own agent.permissions entry wins.
No network: httpx.MockTransport plays the provider, a fake resolver plays DNS.
"""

from __future__ import annotations

import base64
import hashlib
import json
import stat
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from engine.integrations.channels.base import SecretStore
from engine.integrations.connectors import catalog, hub, saved
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.mcp_oauth import McpOAuthManager, TokenVault
from engine.security.permissions.permission_manager import PermissionManager
from engine.tools.framework.registry import ToolRegistry

ORIGIN = "http://127.0.0.1:8781"
PORTS = {8780, 8781}
DNS = {"oauth2.googleapis.com": "142.250.180.10", "accounts.google.com": "142.250.180.11"}
SECRET = "tok-very-secret-1234567890"


async def fake_resolver(host, port):
    if host not in DNS:
        raise OSError("unknown host")
    return [DNS[host]]


class FakeGoogle:
    """The token endpoint: checks the code, the PKCE verifier against the challenge, the client and its secret."""

    def __init__(self):
        self.challenge = ""
        self.forms: list[dict] = []
        self.refresh = "refresh-xyz"

    def handler(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) != "https://oauth2.googleapis.com/token":
            return httpx.Response(404)
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        self.forms.append(form)
        expected = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
        if (form.get("grant_type") != "authorization_code" or form.get("code") != "good-code"
                or expected.decode().rstrip("=") != self.challenge or form.get("client_id") != "cid.apps"
                or form.get("client_secret") != "csecret" or form.get("redirect_uri") != ORIGIN + "/"):
            return httpx.Response(400, json={"error": "invalid_grant"})
        body = {"access_token": "access-1", "expires_in": 3600, "token_type": "Bearer"}
        if self.refresh:
            body["refresh_token"] = self.refresh
        return httpx.Response(200, json=body)


@pytest.fixture()
def api(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    for name in ("CARLEGID_CONNECTOR_TODOIST", "CARLEGID_CONNECTOR_GOOGLE"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        yield client


def fake_provider(api, tmp_path) -> FakeGoogle:
    provider = FakeGoogle()

    def factory(**options):
        return httpx.AsyncClient(transport=httpx.MockTransport(provider.handler), **options)

    vault = TokenVault(tmp_path / "tokens.json", SecretStore(tmp_path / "keys", "k", "CARLEGID_TEST_NO_ENV"))
    api.app.state.services.mcp_oauth = McpOAuthManager(vault, http_factory=factory, resolver=fake_resolver, ports=PORTS)
    return provider


def secrets_dir(api):
    return api.app.state.services.settings.paths.data_dir / "secrets"


# --------------------------------------------------------------------------- the list and the changes

def test_the_list_has_every_entry_by_area_and_the_archived_mcp_successors(api):
    view = api.get("/api/connectors").json()
    assert {row["name"] for row in view["connectors"]} == set(catalog.CATALOG)
    assert view["groups"] == ["documents", "work", "infra", "databases", "science", "automation", "commerce"]
    rows = {row["name"]: row for row in view["connectors"]}
    assert rows["todoist"]["enabled"] is False and rows["todoist"]["secret"] == "none"
    assert rows["stripe"]["read_only"] is True and rows["google"]["oauth"] is True
    assert rows["salesforce"]["oauth"] is True and rows["todoist"]["oauth"] is False
    assert rows["microsoft365"]["options_known"] == ["tenant"]
    archived = {entry["id"]: entry for entry in view["archived_mcp"]}
    assert archived["github"]["replaced_by"] == "github-remote"
    assert archived["github"]["replaced_by_name"].startswith("GitHub")


def test_a_change_is_applied_at_once_and_kept_for_the_next_start(api):
    services = api.app.state.services
    answer = api.put("/api/connectors/todoist", json={"enabled": True, "permission": "auto"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["tool"] == "connector_todoist" and answer.json()["permission"] == "auto"
    assert services.tools.get("connector_todoist") is not None
    assert services.permissions.policy_for("connector_todoist") == "auto"
    path = saved.saved_path(services.settings)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text())["todoist"] == {"enabled": True, "permission": "auto"}
    fresh = SimpleNamespace(integrations={}, paths=services.settings.paths)
    assert saved.load_saved(fresh) == 1
    assert fresh.integrations["connectors"]["services"]["todoist"]["permission"] == "auto"
    off = api.put("/api/connectors/todoist", json={"enabled": False}).json()
    assert off["tool"] == "" and services.tools.get("connector_todoist") is None


@pytest.mark.parametrize("name, body, status", [
    ("stripe", {"writes": True}, 400),                      # read-only in CarlEgid, whatever is asked
    ("todoist", {"permission": "always"}, 400),
    ("todoist", {"url": "file:///etc/passwd"}, 400),
    ("todoist", {"options": {"Bad Name": "x"}}, 400),
    ("nothing-like-this", {"enabled": True}, 404),
])
def test_wrong_changes_are_refused(api, name, body, status):
    assert api.put(f"/api/connectors/{name}", json=body).status_code == status


def test_a_planned_entry_cannot_be_turned_on(api):
    planned = next((spec for spec in catalog.CATALOG.values() if spec.status != "native"), None)
    if planned is None:
        pytest.skip("no planned entry in the catalogue")
    assert api.put(f"/api/connectors/{planned.name}", json={"enabled": True}).status_code == 400


# --------------------------------------------------------------------------- the secret

def test_the_secret_is_written_mode_600_and_never_sent_back(api):
    answer = api.put("/api/connectors/todoist/secret", json={"secret": SECRET})
    assert answer.status_code == 200, answer.text
    assert answer.json()["secret"] == "file" and SECRET not in answer.text
    path = secrets_dir(api) / "connector_todoist"
    assert path.read_text() == SECRET and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert SECRET not in api.get("/api/connectors").text
    assert api.delete("/api/connectors/todoist/secret").json()["secret"] == "none" and not path.exists()


def test_a_refused_secret_is_not_echoed(api):
    for body in ({"secret": 12345678901234}, {"secret": "line\nbreak" + SECRET}, {"secret": ["x", SECRET]}):
        answer = api.put("/api/connectors/todoist/secret", json=body)
        assert answer.status_code in (400, 422)
        assert SECRET not in answer.text and "12345678901234" not in answer.text
    missing = api.post("/api/connectors/google/oauth/start", json={"client_id": "c", "client_secret": SECRET})
    assert missing.status_code == 422 and SECRET not in missing.text   # the body echoed without its secret


def test_network_users_cannot_see_or_change_connectors(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "boss", "password": "secret1234-test-passphrase"})
        member = local.post("/api/auth/register", json={"username": "member", "password": "secret1234-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {member['token']}"}
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        for method, path, body in (("get", "/api/connectors", None), ("put", "/api/connectors/todoist", {}),
                                   ("put", "/api/connectors/todoist/secret", {"secret": "x"}),
                                   ("delete", "/api/connectors/todoist/secret", None),
                                   ("post", "/api/connectors/google/oauth/start",
                                    {"origin": "http://192.168.1.10:8781", "client_id": "c"}),
                                   ("post", "/api/connectors/oauth/complete", {"state": "x"})):
            answer = getattr(lan, method)(path, headers=headers, **({"json": body} if body is not None else {}))
            assert answer.status_code == 403, (path, answer.text)


# --------------------------------------------------------------------------- the OAuth sign-in

def _start(api, writes=False, headers=None):
    if writes:
        assert api.put("/api/connectors/google", json={"writes": True}).status_code == 200
    answer = api.post("/api/connectors/google/oauth/start", headers=headers or {},
                      json={"origin": ORIGIN, "client_id": "cid.apps", "client_secret": "csecret"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["redirect_uri"] == ORIGIN + "/"
    return parse_qs(urlsplit(answer.json()["authorization_url"]).query), answer.json()["authorization_url"]


def test_sign_in_asks_the_read_scopes_with_pkce_and_stores_the_refresh_record(api, tmp_path):
    provider = fake_provider(api, tmp_path)
    query, url = _start(api)
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert query["code_challenge_method"] == ["S256"] and query["access_type"] == ["offline"]
    assert query["redirect_uri"] == [ORIGIN + "/"] and "client_secret" not in query and "resource" not in query
    scopes = query["scope"][0].split()
    assert "https://www.googleapis.com/auth/drive.readonly" in scopes
    assert not any(scope.endswith(("gmail.compose", "calendar.events", "/spreadsheets")) for scope in scopes)
    provider.challenge = query["code_challenge"][0]
    done = api.post("/api/connectors/oauth/complete", json={"state": query["state"][0], "code": "good-code"})
    assert done.status_code == 200, done.text
    assert done.json()["connector"]["secret"] == "file"
    assert "refresh-xyz" not in done.text and "csecret" not in done.text and "access-1" not in done.text
    path = secrets_dir(api) / "connector_google"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    config = ServiceConfig(name="google")
    assert Credential(config, secrets_dir(api)).refresh_record() == {
        "client_id": "cid.apps", "client_secret": "csecret", "refresh_token": "refresh-xyz"}
    again = api.post("/api/connectors/oauth/complete", json={"state": query["state"][0], "code": "good-code"})
    assert again.status_code == 400                                    # single use


def test_the_write_scopes_are_asked_only_while_writes_are_on(api, tmp_path):
    fake_provider(api, tmp_path)
    query, _ = _start(api, writes=True)
    assert "https://www.googleapis.com/auth/gmail.compose" in query["scope"][0].split()


def test_a_wrong_state_or_verifier_is_refused_and_nothing_stored(api, tmp_path):
    provider = fake_provider(api, tmp_path)
    query, _ = _start(api)
    assert api.post("/api/connectors/oauth/complete", json={"state": "forged", "code": "good-code"}).status_code == 400
    provider.challenge = "not-the-challenge"                           # the verifier does not match: the provider refuses
    refused = api.post("/api/connectors/oauth/complete", json={"state": query["state"][0], "code": "good-code"})
    assert refused.status_code == 400 and not (secrets_dir(api) / "connector_google").exists()


def test_the_flow_is_bound_to_the_account_that_started_it(api, tmp_path):
    provider = fake_provider(api, tmp_path)
    tokens = []
    for name in ("alice", "bob"):
        body = api.post("/api/auth/register", json={"username": name, "password": "secret1234-test-passphrase"}).json()
        tokens.append({"Authorization": f"Bearer {body['token']}"})
    query, _ = _start(api, headers=tokens[0])
    provider.challenge = query["code_challenge"][0]
    stolen = api.post("/api/connectors/oauth/complete", headers=tokens[1],
                      json={"state": query["state"][0], "code": "good-code"})
    assert stolen.status_code in (400, 403) and not (secrets_dir(api) / "connector_google").exists()  # another account: never the owner (403), or not its own (4xx)


def test_no_refresh_token_is_a_clear_refusal(api, tmp_path):
    provider = fake_provider(api, tmp_path)
    provider.refresh = ""
    query, _ = _start(api)
    provider.challenge = query["code_challenge"][0]
    answer = api.post("/api/connectors/oauth/complete", json={"state": query["state"][0], "code": "good-code"})
    assert answer.status_code == 400 and "refresh token" in answer.json()["detail"]


def test_an_mcp_state_is_not_completed_by_the_connector_route(api, tmp_path):
    assert api.post("/api/connectors/oauth/complete", json={"state": "x", "code": "y"}).status_code == 400
    assert api.post("/api/connectors/todoist/oauth/start", json={"origin": ORIGIN, "client_id": "c"}).status_code == 404


# --------------------------------------------------------------------------- trusted reads

def _settings(tmp_path, services: dict, owner_permissions: dict | None = None):
    return SimpleNamespace(integrations={"connectors": {"services": services}}, paths=SimpleNamespace(data_dir=tmp_path),
                           agent=SimpleNamespace(permissions=owner_permissions or {}))


def test_trusted_reads_run_without_a_dialog_but_every_write_asks(tmp_path):
    registry, permissions = ToolRegistry([]), PermissionManager({})
    settings = _settings(tmp_path, {"todoist": {"enabled": True, "writes": True, "permission": "auto"}})
    assert hub.apply(registry, permissions, settings, "todoist") == "connector_todoist"
    tool = registry.get("connector_todoist")
    assert permissions.policy_for(tool.name) == "auto"
    reads = [op.name for op in catalog.get("todoist").operations if not op.write]
    writes = [op.name for op in catalog.get("todoist").operations if op.write]
    assert reads and writes
    for name in reads:
        assert not tool.always_confirm({"operation": name, "args": {}}, None)
        assert not tool.requires_confirmation({"operation": name, "args": {}}, None)
    for name in writes:
        assert tool.always_confirm({"operation": name, "args": {}}, None)      # auto, full access: still a dialog
    settings.integrations["connectors"]["services"]["todoist"]["permission"] = "ask"
    hub.apply(registry, permissions, settings, "todoist")
    assert permissions.policy_for("connector_todoist") == "ask"               # back to the default at once


def test_the_owner_permission_entry_wins_over_trusted_reads(tmp_path):
    registry, permissions = ToolRegistry([]), PermissionManager({"connector_todoist": "ask"})
    settings = _settings(tmp_path, {"todoist": {"enabled": True, "permission": "auto"}}, {"connector_todoist": "ask"})
    hub.apply(registry, permissions, settings, "todoist")
    assert permissions.policy_for("connector_todoist") == "ask"


def test_apply_never_replaces_a_tool_it_does_not_own(tmp_path, caplog):
    other = SimpleNamespace(name="connector_todoist")
    registry = SimpleNamespace(get=lambda name: other, unregister=lambda name: pytest.fail("unregistered"))
    settings = _settings(tmp_path, {"todoist": {"enabled": True}})
    assert hub.apply(registry, None, settings, "todoist") is None
