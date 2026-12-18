"""
PC-4.2: the identity provider's groups keep CarlEgid's groups in step at every sign-in (engine/security/auth/
sso_groups.py, wired into oidc.account and ldap_auth.sign_in). Against the fake OIDC provider of test_oidc.py and a
fake directory: the mapped groups named by the claim are joined (a missing one created empty), the mapped groups no
longer named are left; a value not in the map is ignored; a group no map names (the owner's own) is never touched;
a group SCIM keeps is left to SCIM; a token without the claim changes nothing, an empty list is a real answer; the
administrator role is never given (whatever the token says) and an administrator's groups are never changed; the
limits follow at once (the cache's version); nested claims and group_map_all; LDAP memberOf (a DN matched without
case, whole or by its cn) and the group search.
"""

from __future__ import annotations

import socketserver
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.security.auth import ldap_client as L
from engine.security.auth import oidc, sso_groups, user_groups
from tests.unit.security.test_oidc import ISSUER, Provider, _sign_in


@pytest.fixture()
def provider(isolated_settings, monkeypatch):
    fake = Provider()
    monkeypatch.setattr(oidc, "TRANSPORT", httpx.MockTransport(fake.handler))
    oidc._discovered.clear()
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        services.settings.integrations["oidc"] = {
            "enabled": True, "label": "Acme", "issuer": ISSUER, "client_id": "carlegid", "create_accounts": True,
            "allowed_domains": ["acme.org"], "groups_claim": "groups",
            "group_map": {"devs": "Developers", "interns": "Interns", "contractors": "Contractors",
                          "new-team": "Fresh Team"}}
        yield fake, client, services


def _names(services, user_id) -> set[str]:
    return {group["name"] for group in user_groups.listing(services) if user_id in group["members"]}


def test_the_mapped_groups_follow_the_claim_and_nothing_else_moves(provider):
    fake, client, services = provider
    owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()["user"]
    assert owner["role"] == "admin"
    own = client.post("/api/groups", json={"name": "Owners pick"}).json()
    developers = client.post("/api/groups", json={"name": "Developers"}).json()
    client.put(f"/api/groups/{developers['id']}", json={"grants": {"model": ["small:1b"]}})
    contractors = client.post("/api/groups", json={"name": "Contractors"}).json()
    with services.database.transaction() as conn:                        # a group SCIM provisioned
        conn.execute("INSERT INTO scim_links (kind, id, external_id, updated_at) VALUES ('group', ?, 'x', 'now')",
                     (contractors["id"],))

    fake.claims = {"groups": ["devs", "interns", "unknown-x", "contractors", "new-team"], "role": "admin",
                   "roles": ["admin"], "is_admin": True}
    done, _ = _sign_in(fake, client)
    assert done.status_code == 200, done.text
    user = done.json()["user"]
    assert user["role"] == "user"                                        # never the administrator role
    assert _names(services, user["id"]) == {"Developers", "Interns", "Fresh Team"}   # Interns, Fresh Team created
    assert "unknown-x" not in {group["name"] for group in user_groups.listing(services)}
    assert user_groups.allowed(services, user["id"], "model") == frozenset({"small:1b"})
    client.put(f"/api/groups/{own['id']}", json={"members": [user["id"]]})        # the owner's own choice

    fake.claims = {"groups": ["devs"]}
    _sign_in(fake, client)
    assert _names(services, user["id"]) == {"Developers", "Owners pick"}           # left the others, kept the owner's

    fake.claims = {}                                                     # no claim at all: nothing changes
    _sign_in(fake, client)
    assert _names(services, user["id"]) == {"Developers", "Owners pick"}

    fake.claims = {"groups": []}                                         # an empty list is an answer
    _sign_in(fake, client)
    assert _names(services, user["id"]) == {"Owners pick"}
    assert user_groups.allowed(services, user["id"], "model") is None    # the limit left with the group, at once
    assert services.users.get(user["id"])["role"] == "user"
    assert services.users.get(owner["id"])["role"] == "admin"


def test_an_administrator_is_never_touched(provider):
    fake, client, services = provider
    owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {owner['token']}"}
    fake.claims = {"sub": "u-owner", "email": "boss@acme.org", "groups": ["interns", "devs"]}
    done, _ = _sign_in(fake, client, headers=headers, link=True)
    assert done.status_code == 200 and done.json()["user"]["role"] == "admin"
    assert _names(services, owner["user"]["id"]) == set()


def test_a_nested_claim_and_group_map_all(provider):
    fake, client, services = provider
    settings = services.settings.integrations["oidc"]
    settings.update({"groups_claim": "realm_access.roles", "group_map_all": True})
    client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"})
    hand = client.post("/api/groups", json={"name": "Ops"}).json()                  # the owner's, same name
    fake.claims = {"realm_access": {"roles": ["devs", "Research", "bad<name>"]}}
    user = _sign_in(fake, client)[0].json()["user"]
    assert _names(services, user["id"]) == {"Developers", "Research"}
    rows = services.database.query("SELECT external_id FROM scim_links WHERE kind = ?", (sso_groups.MARK,))
    assert [row["external_id"] for row in rows] == ["oidc"]                         # Research is marked as managed
    fake.claims = {"realm_access": {"roles": ["Ops"]}}
    _sign_in(fake, client)
    assert _names(services, user["id"]) == {"Ops"}                                  # left Research and Developers
    assert user["id"] in next(g for g in user_groups.listing(services) if g["id"] == hand["id"])["members"]


def test_claim_values():
    assert sso_groups.claim_values({"groups": ["a", 2, "", None]}, "groups") == ["a", "2"]
    assert sso_groups.claim_values({"groups": "one"}, "groups") == ["one"]
    assert sso_groups.claim_values({"https://acme.org/groups": ["x"]}, "https://acme.org/groups") == ["x"]
    assert sso_groups.claim_values({"a": {"b": ["y"]}}, "a.b") == ["y"]
    assert sso_groups.claim_values({}, "groups") is None
    assert sso_groups.claim_values({"groups": {"no": 1}}, "groups") is None
    assert sso_groups.claim_values({"groups": ["x"]}, "") is None


# ------------------------------------------------------------------------------------------------- LDAP

SERVICE = ("cn=carlegid,ou=services,dc=acme,dc=org", "svc" + "-pass")
ANNA = ("uid=anna,ou=people,dc=acme,dc=org", "anna" + "-pass")
STATE = {"member_of": ["CN=Devs,ou=groups,dc=acme,dc=org"], "searched": ["cn=interns,ou=groups,dc=acme,dc=org"]}


def _entry(dn: str, attributes: dict[str, list[str]]) -> bytes:
    body = b"".join(L.element(L.SEQUENCE, L.octets(key) + L.element(0x31, b"".join(L.octets(v) for v in values)))
                    for key, values in attributes.items())
    return L.element(L.SEARCH_ENTRY, L.octets(dn) + L.element(L.SEQUENCE, body))


class Directory(socketserver.BaseRequestHandler):
    def handle(self):
        conn = L.Connection(self.request)
        bound = None
        while True:
            try:
                message, tag, content = conn._read()
            except L.LdapError:
                return
            reply = lambda op: self.request.sendall(L.element(L.SEQUENCE, L.integer(message) + op))  # noqa: E731
            if tag == L.UNBIND:
                return
            if tag == L.BIND_REQUEST:
                parts = L.children(content)
                pair = (parts[1][1].decode(), parts[2][1].decode())
                bound = pair[0] if pair in (SERVICE, ANNA) else None
                reply(L.element(L.BIND_RESPONSE, L.integer(0 if bound else 49, L.ENUMERATED) + L.octets("")
                                + L.octets("")))
            elif tag == L.SEARCH_REQUEST:
                base = L.children(content)[0][1].decode()
                if bound == SERVICE[0] and base.startswith("ou=people"):
                    reply(_entry(ANNA[0], {"displayName": ["Anna"], "memberOf": STATE["member_of"]}))
                elif bound == SERVICE[0] and base.startswith("ou=groups"):
                    for dn in STATE["searched"]:
                        reply(_entry(dn, {"cn": [dn.split(",")[0][3:]]}))
                reply(L.element(L.SEARCH_DONE, L.integer(0, L.ENUMERATED) + L.octets("") + L.octets("")))


@pytest.fixture()
def directory():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Directory)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"ldap://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_the_directory_groups_follow_at_every_sign_in(isolated_settings, directory, monkeypatch):
    from engine.main import create_app

    monkeypatch.setenv("CARLEGID_LDAP_BIND_PASSWORD", SERVICE[1])
    monkeypatch.setitem(STATE, "member_of", ["CN=Devs,ou=groups,dc=acme,dc=org"])
    monkeypatch.setitem(STATE, "searched", ["cn=interns,ou=groups,dc=acme,dc=org"])
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"})
        services = client.app.state.services
        mine = client.post("/api/groups", json={"name": "Hand picked"}).json()
        services.settings.integrations["ldap"] = {
            "enabled": True, "url": directory, "bind_dn": SERVICE[0], "base_dn": "ou=people,dc=acme,dc=org",
            "create_accounts": True, "group_base_dn": "ou=groups,dc=acme,dc=org",
            "group_map": {"cn=devs,ou=groups,dc=acme,dc=org": "Developers", "interns": "Interns",
                          "cn=admins,ou=groups,dc=acme,dc=org": "Admins"}}
        login = lambda: client.post("/api/auth/login", json={"username": "anna", "password": ANNA[1]})  # noqa: E731
        first = login()
        assert first.status_code == 200, first.text
        user = first.json()["user"]
        assert user["role"] == "user"
        assert _names(services, user["id"]) == {"Developers", "Interns"}
        client.put(f"/api/groups/{mine['id']}", json={"members": [user["id"]]})
        STATE["member_of"] = ["cn=admins,ou=groups,dc=acme,dc=org", "cn=unmapped,ou=groups,dc=acme,dc=org"]
        STATE["searched"] = []
        assert login().json()["user"]["role"] == "user"                    # "Admins" is a group, never the role
        assert _names(services, user["id"]) == {"Admins", "Hand picked"}


def test_group_values_and_an_unread_directory_changes_nothing():
    from engine.security.auth import ldap_auth

    assert ldap_auth.group_values({"mail": ["a@b"]}) is None
    assert ldap_auth.group_values({"memberof": ["cn=a"], ldap_auth.GROUPS: ["cn=a", "cn=b"]}) == ["cn=a", "cn=b"]
    assert ldap_auth.group_values({ldap_auth.GROUPS: []}) == []
