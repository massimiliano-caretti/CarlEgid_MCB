"""
FEAT-20: SCIM 2.0 provisioning (engine/security/auth/scim.py, engine/api/routes/system/scim.py), as an identity
provider calls it: off by default and without a token of 32+ characters (401); a wrong token counts toward the
sign-in limit; a user is created as an ordinary account (an e-mail userName becomes a valid name), found by filter,
renamed and disabled by PATCH (no sign-in, sessions ended, its API keys refused), enabled again by PUT, and DELETE
disables it, never deletes it; an administrator is never listed, changed or disabled; groups map to the owner's
groups of accounts (members added, removed, replaced; the owner's administrators kept); the OIDC sign-in of a
verified e-mail reaches the account SCIM provisioned for it.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

TOKEN = "s" * 20 + "c" * 20                     # 40 characters, built here (never a real secret)


def _client(isolated_settings, monkeypatch, enabled=True):
    from engine.main import create_app

    monkeypatch.setenv("CARLEGID_SCIM_TOKEN", TOKEN)
    client = TestClient(create_app(), client=("127.0.0.1", 50000))
    client.__enter__()
    client.app.state.services.settings.integrations["scim"] = {"enabled": enabled}
    return client


def _auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/scim+json"}


def test_off_or_a_wrong_token_is_refused(isolated_settings, monkeypatch):
    client = _client(isolated_settings, monkeypatch, enabled=False)
    try:
        assert client.get("/scim/v2/Users", headers=_auth()).status_code == 401
        client.app.state.services.settings.integrations["scim"] = {"enabled": True}
        refused = client.get("/scim/v2/Users", headers=_auth("x" * 40))
        assert refused.status_code == 401 and refused.json()["schemas"][0].endswith(":Error")
        assert client.get("/scim/v2/Users", headers={}).status_code == 401
        assert client.get("/scim/v2/ServiceProviderConfig", headers=_auth()).json()["patch"]["supported"] is True
    finally:
        client.__exit__(None, None, None)


def test_users_are_provisioned_disabled_and_never_deleted(isolated_settings, monkeypatch):
    client = _client(isolated_settings, monkeypatch)
    try:
        owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()["user"]
        body = {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "userName": "anna.bianchi@acme.org",
                "externalId": "e-1", "name": {"givenName": "Anna", "familyName": "Bianchi"},
                "emails": [{"value": "Anna.Bianchi@acme.org", "primary": True}], "active": True}
        made = client.post("/scim/v2/Users", json=body, headers=_auth())
        assert made.status_code == 201, made.text
        user = made.json()
        assert user["userName"] == "anna.bianchi" and user["displayName"] == "Anna Bianchi" and user["active"]
        assert client.post("/scim/v2/Users", json=body, headers=_auth()).status_code == 409     # externalId taken
        found = client.get('/scim/v2/Users?filter=userName eq "anna.bianchi"', headers=_auth()).json()
        assert found["totalResults"] == 1 and found["Resources"][0]["id"] == user["id"]
        assert client.get('/scim/v2/Users?filter=title co "x"', headers=_auth()).status_code == 400
        listed = client.get("/scim/v2/Users", headers=_auth()).json()
        assert owner["id"] not in [item["id"] for item in listed["Resources"]]                 # never the owner
        assert client.patch(f"/scim/v2/Users/{owner['id']}", json={"Operations": []}, headers=_auth()).status_code in (400, 403)
        services = client.app.state.services
        services.users.update_profile(user["id"], new_password="password123-test-passphrase")
        signed = client.post("/api/auth/login", json={"username": "anna.bianchi", "password": "password123-test-passphrase"})
        assert signed.status_code == 200
        session = {"Authorization": f"Bearer {signed.json()['token']}"}
        assert client.get("/api/auth/me", headers=session).json().get("user")
        patch = {"schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"], "Operations": [
            {"op": "replace", "value": {"active": False, "displayName": "Anna B."}}]}
        changed = client.patch(f"/scim/v2/Users/{user['id']}", json=patch, headers=_auth()).json()
        assert changed["active"] is False and changed["displayName"] == "Anna B."
        assert not client.get("/api/auth/me", headers=session).json().get("user")              # its session ended
        assert client.post("/api/auth/login", json={"username": "anna.bianchi", "password": "password123-test-passphrase"}).status_code != 200
        again = client.put(f"/scim/v2/Users/{user['id']}", json={**body, "active": True}, headers=_auth()).json()
        assert again["active"] is True
        assert client.delete(f"/scim/v2/Users/{user['id']}", headers=_auth()).status_code == 204
        kept = services.users.get(user["id"])
        assert kept is not None and kept["disabled"]                                          # disabled, not deleted
    finally:
        client.__exit__(None, None, None)


def test_groups_follow_the_provider_and_keep_the_owners_admins(isolated_settings, monkeypatch):
    client = _client(isolated_settings, monkeypatch)
    try:
        owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()["user"]
        ids = [client.post("/scim/v2/Users", json={"userName": name}, headers=_auth()).json()["id"]
               for name in ("anna", "marco", "lucia")]
        group = client.post("/scim/v2/Groups", json={"displayName": "Students", "members": [{"value": ids[0]}]},
                            headers=_auth()).json()
        from engine.security.auth import user_groups

        services = client.app.state.services
        user_groups.update(services, group["id"], members=[*user_groups.listing(services)[0]["members"], owner["id"]])
        op = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
        client.patch(f"/scim/v2/Groups/{group['id']}", json={"schemas": [op], "Operations": [
            {"op": "add", "path": "members", "value": [{"value": ids[1]}, {"value": ids[2]}]}]}, headers=_auth())
        client.patch(f"/scim/v2/Groups/{group['id']}", json={"schemas": [op], "Operations": [
            {"op": "remove", "path": f'members[value eq "{ids[0]}"]'}]}, headers=_auth())
        members = set(client.get(f"/scim/v2/Groups/{group['id']}", headers=_auth()).json()["members"][i]["value"]
                      for i in range(3))
        assert members == {owner["id"], ids[1], ids[2]}
        client.put(f"/scim/v2/Groups/{group['id']}", json={"displayName": "Class A", "members": [{"value": ids[0]}]},
                   headers=_auth())
        final = client.get('/scim/v2/Groups?filter=displayName eq "Class A"', headers=_auth()).json()["Resources"][0]
        assert {member["value"] for member in final["members"]} == {owner["id"], ids[0]}       # the admin kept
        assert client.delete(f"/scim/v2/Groups/{group['id']}", headers=_auth()).status_code == 204
        assert user_groups.listing(services) == []
    finally:
        client.__exit__(None, None, None)


def test_the_oidc_sign_in_reaches_the_provisioned_account(isolated_settings, monkeypatch):
    from engine.security.auth import oidc

    client = _client(isolated_settings, monkeypatch)
    try:
        services = client.app.state.services
        made = client.post("/scim/v2/Users", json={"userName": "anna@acme.org", "emails": [{"value": "anna@acme.org"}]},
                           headers=_auth()).json()
        services.settings.integrations["oidc"] = {"enabled": True, "issuer": "http://x", "client_id": "c"}
        claims = {"iss": "http://x", "sub": "u-1", "email": "ANNA@acme.org", "email_verified": True}
        assert oidc.account(services, services.settings, claims, None)["id"] == made["id"]
        unverified = {**claims, "sub": "u-2", "email_verified": False}
        try:
            oidc.account(services, services.settings, unverified, None)
            raise AssertionError("an unverified e-mail reached an account")
        except oidc.OidcProblem:
            pass
    finally:
        client.__exit__(None, None, None)
