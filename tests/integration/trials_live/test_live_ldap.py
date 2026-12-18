"""
Signing in with the company directory (engine/security/auth/ldap_client.py, ldap_auth.py, sso_groups.py) against a
real OpenLDAP: the osixia/openldap stand-in of scripts/trials/trial_ldap.py on 127.0.0.1, its own self-signed CA,
people under ou=people and groups (groupOfUniqueNames, memberOf overlay) under ou=groups. Through the login route of
an in-process app (TestClient: no engine is started), one check per switch:

  integrations.ldap.enabled        off: the directory's password does not sign in; on: it does, a wrong one does not
  integrations.ldap.start_tls      ldap:// upgraded with StartTLS and the certificate VERIFIED against the stand-in's
                                   CA: without that CA the sign-in is refused (never a password over an unchecked TLS)
  integrations.ldap.create_accounts  on: a first sign-in creates an ordinary account, the next finds the same one;
                                   off: a directory user with no linked account is refused
  integrations.ldap.group_map_all  on: the directory's groups (memberOf + the group search) become CarlEgid groups of
                                   their cn; off: only the mapped group follows
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

OWNER = {"username": "boss", "password": "password123-test-passphrase"}


def _options(standin: dict, **extra) -> dict:
    return {"enabled": True, "url": f"ldap://localhost:{standin['port']}", "start_tls": True,
            "ca_file": standin["ca_file"], "bind_dn": standin["bind_dn"], "base_dn": standin["people"],
            "user_filter": "(uid={username})", "create_accounts": True, "timeout_s": 10, **extra}


@pytest.fixture()
def app(standin, isolated_settings, monkeypatch):
    from engine.main import create_app

    monkeypatch.setenv("CARLEGID_LDAP_BIND_PASSWORD", standin["bind_password"])
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/auth/register", json=OWNER).status_code == 200
        yield client


def _login(client, name: str, password: str):
    return client.post("/api/auth/login", json={"username": name, "password": password})


def _groups(client, user_id: str) -> set[str]:
    from engine.security.auth import user_groups

    services = client.app.state.services
    return {group["name"] for group in user_groups.listing(services) if user_id in group["members"]}


def test_ldap_enabled_signs_in_with_the_directory_password(standin, app):
    settings = app.app.state.services.settings
    alex = standin["people_rows"]["alex"]
    assert _login(app, "alex", alex["password"]).status_code == 401            # off: never asked
    settings.integrations["ldap"] = _options(standin)
    first = _login(app, "alex", alex["password"])
    assert first.status_code == 200, first.text
    assert first.json()["user"]["role"] == "user"
    assert _login(app, "alex", "not-the-password").status_code == 401


def test_ldap_start_tls_verifies_the_certificate(standin, app):
    settings = app.app.state.services.settings
    alex = standin["people_rows"]["alex"]
    settings.integrations["ldap"] = _options(standin, ca_file="")               # the system's CAs only
    assert _login(app, "alex", alex["password"]).status_code == 401
    settings.integrations["ldap"] = _options(standin)                           # the stand-in's CA
    assert _login(app, "alex", alex["password"]).status_code == 200


def test_ldap_create_accounts(standin, app):
    settings = app.app.state.services.settings
    alex, sam = standin["people_rows"]["alex"], standin["people_rows"]["sam"]
    settings.integrations["ldap"] = _options(standin)
    first = _login(app, "alex", alex["password"]).json()["user"]
    assert first["display_name"] == alex["name"]
    assert _login(app, "alex", alex["password"]).json()["user"]["id"] == first["id"]
    settings.integrations["ldap"] = _options(standin, create_accounts=False)
    assert _login(app, "sam", sam["password"]).status_code == 401                # no linked account: refused
    assert _login(app, "alex", alex["password"]).json()["user"]["id"] == first["id"]   # a linked one still works


def test_ldap_group_map_all(standin, app):
    settings = app.app.state.services.settings
    alex = standin["people_rows"]["alex"]
    developers = f"cn=developers,{standin['groups']}"
    groups = {"group_base_dn": standin["groups"], "group_filter": "(uniqueMember={dn})"}
    settings.integrations["ldap"] = _options(standin, group_map={developers: "Developers"}, **groups)
    user = _login(app, "alex", alex["password"]).json()["user"]
    assert _groups(app, user["id"]) == {"Developers"}                           # only the mapped one
    settings.integrations["ldap"] = _options(standin, group_map={developers: "Developers"}, group_map_all=True,
                                             **groups)
    _login(app, "alex", alex["password"])
    assert _groups(app, user["id"]) == {"Developers", "reviewers"}              # the unmapped one by its cn
