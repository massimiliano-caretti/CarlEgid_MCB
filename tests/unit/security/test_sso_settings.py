"""
PC-4.2: the owner's company sign-in settings (engine/security/auth/sso_settings.py, routes /api/sso). The page reads
the defaults (groups claim "groups", empty maps, off); a save writes only the changed keys into settings.local.yaml
(read back by a fresh load) and applies them at once; a secret goes to data/secrets, never into a settings file and
never back to the page; wrong values are refused in plain words (a secret typed where the variable's NAME goes, an
unknown group name, a plain ldap:// to another computer, a filter without its placeholder, turning on without the
needed fields); "Test connection" reads the provider's discovery document and keys through the fake provider and
binds the fake directory's service account, each step in plain words, never a secret.
"""

from __future__ import annotations

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from engine.security.auth import oidc
from tests.unit.security.test_oidc import ISSUER, Provider
from tests.unit.security.test_sso_groups import SERVICE, directory  # noqa: F401  (the fake directory fixture)

SECRET = "client-" + "secret-value-123"


@pytest.fixture()
def owner(isolated_settings, tmp_path, monkeypatch):
    fake = Provider()
    monkeypatch.setattr(oidc, "TRANSPORT", httpx.MockTransport(fake.handler))
    monkeypatch.delenv("CARLEGID_OIDC_CLIENT_SECRET", raising=False)
    oidc._discovered.clear()
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        yield client, client.app.state.services, tmp_path / "settings.local.yaml"


def test_defaults_save_round_trip_and_the_secret_stays_out(owner):
    client, services, local = owner
    view = client.get("/api/sso").json()
    assert view["oidc"]["enabled"] is False and view["oidc"]["groups_claim"] == "groups"
    assert view["oidc"]["group_map"] == {} and view["oidc"]["group_map_all"] is False and view["oidc"]["secret"] is None
    assert view["ldap"]["group_filter"] == "(member={dn})" and view["ldap"]["group_map"] == {}
    client.post("/api/groups", json={"name": "Developers"})
    assert client.get("/api/sso").json()["groups"] == ["Developers"]

    values = {"enabled": True, "label": "Acme", "issuer": ISSUER, "client_id": "carlegid",
              "scopes": "openid  email profile groups", "allowed_domains": ["@Acme.org", "acme.org"],
              "groups_claim": "groups", "group_map": {"devs": "Developers", "ops": "Operations"},
              "group_map_all": False, "create_accounts": False, "secret_env_var": "CARLEGID_OIDC_CLIENT_SECRET"}
    saved = client.put("/api/sso/oidc", json={"values": values, "secret": SECRET})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert set(body["changed"]) == {"enabled", "label", "issuer", "client_id", "scopes", "allowed_domains",
                                    "group_map", "secret"}
    assert body["oidc"]["ready"] is True and body["oidc"]["secret"] == "file"
    assert body["oidc"]["allowed_domains"] == ["acme.org"] and body["oidc"]["scopes"] == "openid email profile groups"
    assert SECRET not in saved.text and SECRET not in local.read_text(encoding="utf-8")
    written = yaml.safe_load(local.read_text(encoding="utf-8"))["integrations"]["oidc"]
    assert written["group_map"] == {"devs": "Developers", "ops": "Operations"} and "groups_claim" not in written
    assert oidc.enabled(services.settings) and oidc._secret(services.settings) == SECRET
    assert client.get("/api/config").json()["access"]["oidc"] == {"enabled": True, "label": "Acme"}

    from engine.core import settings as settings_module
    from engine.core.settings import integration_options

    settings_module.get_settings.cache_clear()
    fresh = integration_options(settings_module.get_settings(), "oidc")                 # read back from the files
    assert fresh["group_map"] == {"devs": "Developers", "ops": "Operations"} and fresh["enabled"] is True
    assert fresh["groups_claim"] == "groups" and fresh["allowed_domains"] == ["acme.org"]
    again = client.put("/api/sso/oidc", json={"values": values})
    assert again.json()["changed"] == []                                     # nothing changed, nothing written
    assert integration_options(services.settings, "oidc")["group_map"]["ops"] == "Operations"


@pytest.mark.parametrize("section, values, words", [
    ("oidc", {"enabled": True}, "issuer and client_id"),
    ("oidc", {"secret_env_var": "sk-live secret"}, "NAME of an environment variable"),
    ("oidc", {"group_map": {"devs": "<script>"}}, "not a group name"),
    ("oidc", {"issuer": "ftp://login.acme.org"}, "https://"),
    ("oidc", {"scopes": "email profile"}, "openid"),
    ("oidc", {"allowed_domains": ["not a domain"]}, "not a domain"),
    ("oidc", {"role_claim": "roles"}, "unknown setting"),
    ("ldap", {"url": "ldap://ldap.acme.org"}, "in clear"),
    ("ldap", {"user_filter": "(uid=anna)"}, "{username}"),
    ("ldap", {"group_filter": "(member=x)"}, "{dn} or {username}"),
    ("ldap", {"group_filter": "(member={dn}*)"}, "group_filter"),
    ("ldap", {"enabled": True, "url": "ldaps://ldap.acme.org"}, "base_dn"),
])
def test_wrong_values_are_refused_in_plain_words(owner, section, values, words):
    client, _, local = owner
    refused = client.put(f"/api/sso/{section}", json={"values": values})
    assert refused.status_code == 400 and words in refused.json()["detail"], refused.text
    assert not local.exists() or "integrations" not in local.read_text(encoding="utf-8")


def test_an_unknown_section_is_404(owner):
    client, _, _ = owner
    assert client.put("/api/sso/saml", json={"values": {}}).status_code == 404
    assert client.post("/api/sso/saml/test", json={"values": {}}).status_code == 404


def test_the_oidc_connection_test(owner):
    client, _, _ = owner
    assert client.post("/api/sso/oidc/test", json={"values": {}}).json() == {
        "ok": False, "steps": [{"step": "discovery", "ok": False, "detail": "no issuer yet"}]}
    answer = client.post("/api/sso/oidc/test", json={"values": {"issuer": ISSUER}}).json()
    assert answer["ok"] is True
    steps = {step["step"]: step for step in answer["steps"]}
    assert steps["discovery"]["ok"] and steps["keys"]["detail"] == "signing keys published: 1"
    assert steps["secret"]["detail"].startswith("none")
    wrong = client.post("/api/sso/oidc/test", json={"values": {"issuer": ISSUER + "/other"}}).json()
    assert wrong["ok"] is False and wrong["steps"][0]["step"] == "discovery"
    blocked = client.post("/api/sso/oidc/test", json={"values": {"issuer": "http://169.254.169.254/x"}}).json()
    assert blocked["ok"] is False and "refused" in blocked["steps"][0]["detail"]          # the SSRF guard


def test_the_ldap_connection_test(owner, directory, monkeypatch):  # noqa: F811
    client, _, _ = owner
    values = {"url": directory, "bind_dn": SERVICE[0], "base_dn": "ou=people,dc=acme,dc=org"}
    monkeypatch.setenv("CARLEGID_LDAP_BIND_PASSWORD", SERVICE[1])
    answer = client.post("/api/sso/ldap/test", json={"values": values})
    assert answer.status_code == 200, answer.text
    assert answer.json()["ok"] is True
    assert [step["step"] for step in answer.json()["steps"]] == ["connect", "bind", "base"]
    assert SERVICE[1] not in answer.text
    monkeypatch.setenv("CARLEGID_LDAP_BIND_PASSWORD", "wrong")
    refused = client.post("/api/sso/ldap/test", json={"values": values}).json()
    assert refused["ok"] is False and refused["steps"][1]["step"] == "bind"
    assert "refused" in refused["steps"][1]["detail"]
    assert "wrong" not in str(refused)
    remote = client.post("/api/sso/ldap/test", json={"values": {"url": "ldap://ldap.acme.org"}})
    assert remote.status_code == 400                                                    # never a password in clear
