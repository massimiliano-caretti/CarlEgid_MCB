"""
PC-4.4 routes (engine/api/routes/system/admin.py, engine/security/auth/admin_people.py, engine/maintenance/
audit_query.py): the panel is the administrator's only; people with their groups, sign-in source and last sign-in;
the owner's account keeps its role, nobody demotes or disables themselves, the last administrator stays; a disabled
account is signed out at once; every change is an "admin:" row of the audit log, shown in the overview; the quotas'
switch and rows; every collection with its owner and groups; the audit log of every account, filtered, paged and as
CSV (a formula cell neutralised).
"""

from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient

LAN = ("192.168.1.50", 50001)


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        people = {}
        for name in ("boss", "anna", "luca"):                     # the first account is the administrator (owner)
            answer = client.post("/api/auth/register", json={"username": name, "password": "password123-test-passphrase"}).json()
            people[name] = ({"Authorization": f"Bearer {answer['token']}"}, answer["user"]["id"])
        yield client, services, people
        services.settings.integrations.pop("quotas", None)


def test_the_panel_is_the_administrators_only(app):
    client, _, people = app
    lan = TestClient(client.app, client=LAN)
    for path in ("/api/admin/overview", "/api/admin/people", "/api/admin/quotas", "/api/admin/collections",
                 "/api/admin/audit", "/api/admin/audit/choices", "/api/admin/audit.csv"):
        assert lan.get(path, headers=people["anna"][0]).status_code == 403, path
        assert client.get(path, headers=people["anna"][0]).status_code == 403, path      # a user, even here
        assert client.get(path, headers=people["boss"][0]).status_code == 200, path
    assert lan.patch(f"/api/admin/people/{people['luca'][1]}", json={"disabled": True},
                     headers=people["anna"][0]).status_code == 403
    assert lan.get("/api/quotas/mine", headers=people["anna"][0]).json()["limited"] is False


def test_people_with_groups_sources_and_last_sign_in(app):
    client, services, people = app
    anna, luca = people["anna"][1], people["luca"][1]
    group = client.post("/api/groups", json={"name": "Lab"}).json()["id"]
    client.put(f"/api/groups/{group}", json={"members": [anna]})
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO oidc_identities (issuer, subject, user_id, created_at) VALUES ('i', 's', ?, 'x')",
                     (anna,))
        conn.execute("INSERT INTO scim_links (kind, id, external_id, email, updated_at) VALUES ('ldap', ?, 'dn', "
                     "NULL, 'x')", (luca,))
    found = client.get("/api/admin/people", headers=people["boss"][0]).json()
    assert found["you"] == people["boss"][1]
    rows = {row["username"]: row for row in found["people"]}
    assert rows["boss"]["owner"] and rows["boss"]["role"] == "admin" and rows["boss"]["source"] == "local"
    assert rows["anna"]["groups"] == [{"id": group, "name": "Lab"}] and rows["anna"]["sources"] == ["sso"]
    assert rows["luca"]["source"] == "ldap" and rows["luca"]["last_sign_in"] and not rows["luca"]["disabled"]


def test_the_guards_and_the_audit_of_every_change(app):
    client, services, people = app
    boss_headers, boss = people["boss"]
    anna_headers, anna = people["anna"]
    url = "/api/admin/people/{}"
    refused = client.patch(url.format(boss), json={"role": "user"}, headers=boss_headers)
    assert refused.status_code == 400 and "owner's account" in refused.json()["detail"]
    promoted = client.patch(url.format(anna), json={"role": "admin"}, headers=boss_headers).json()
    assert promoted["role"] == "admin"
    assert client.patch(url.format(anna), json={"role": "user"}, headers=anna_headers).status_code == 400   # herself
    assert client.patch(url.format(boss), json={"disabled": True}, headers=anna_headers).status_code == 400  # owner
    assert client.patch(url.format(anna), json={"role": "nobody"}, headers=boss_headers).status_code == 400
    assert client.patch(url.format("0" * 32), json={"disabled": True}, headers=boss_headers).status_code == 404
    disabled = client.patch(url.format(anna), json={"disabled": True}, headers=boss_headers).json()
    assert disabled["disabled"] is True
    assert client.get("/api/auth/me", headers=anna_headers).json().get("user") is None   # signed out at once
    assert client.post("/api/auth/login", json={"username": "anna", "password": "password123-test-passphrase"}).status_code != 200
    client.patch(url.format(anna), json={"disabled": False}, headers=boss_headers)
    actions = [row["action"] for row in client.get("/api/admin/overview", headers=boss_headers).json()
               ["recent_actions"]]
    assert actions[:3] == ["enable", "disable", "role"]


def test_the_last_administrator_always_stays(app):
    client, services, people = app
    boss = people["boss"][1]
    with services.database.transaction() as conn:              # the owner's own account, then another admin
        conn.execute("UPDATE users SET created_at = '2020-01-01' WHERE id = ?", (people["anna"][1],))
        conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (people["anna"][1],))
    from engine.security.auth import admin_people
    assert admin_people.owner_account(services) == people["anna"][1]
    assert client.patch(f"/api/auth/users/{boss}", json={"role": "user"}).json()["role"] == "user"  # two: allowed
    with services.database.transaction() as conn:
        conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (boss,))
        conn.execute("UPDATE users SET role = 'user' WHERE id = ?", (people["anna"][1],))
    with pytest.raises(admin_people.AdminRefused):
        admin_people.change(services, None, boss, disabled=True)     # the only one left
    answer = client.patch(f"/api/auth/users/{boss}", json={"role": "user"})       # the old route keeps it too
    assert answer.status_code == 400 and "one administrator" in answer.json()["detail"]
    assert client.delete(f"/api/auth/users/{boss}").status_code == 400


def test_quota_settings_and_rows(app):
    client, services, people = app
    headers, anna = people["boss"][0], people["anna"][1]
    view = client.get("/api/admin/quotas", headers=headers).json()
    assert view["settings"] == {"enabled": False, "messages_per_day": 0, "tokens_per_day": 0} and view["rows"] == []
    saved = client.put("/api/admin/quotas/settings", json={"enabled": True, "messages_per_day": 40,
                                                            "tokens_per_day": 0}, headers=headers)
    assert saved.status_code == 200 and services.settings.integrations["quotas"]["enabled"] is True
    assert client.put("/api/admin/quotas/settings", json={"enabled": True, "messages_per_day": -1},
                      headers=headers).status_code == 400
    row = client.put(f"/api/admin/quotas/user/{anna}", json={"messages_per_day": 3}, headers=headers).json()
    assert row["messages_per_day"] == 3 and row["tokens_per_day"] is None
    assert client.put(f"/api/admin/quotas/user/{people['boss'][1]}", json={"messages_per_day": 3},
                      headers=headers).status_code == 400
    assert client.put("/api/admin/quotas/team/x", json={"messages_per_day": 3}, headers=headers).status_code == 404
    accounts = {row["name"]: row for row in client.get("/api/admin/quotas", headers=headers).json()["accounts"]}
    assert accounts["anna"]["limits"]["messages_per_day"] == {"limit": 3, "source": "user"}
    assert accounts["luca"]["limits"]["messages_per_day"] == {"limit": 40, "source": "default"}
    assert accounts["boss"]["admin"] and accounts["boss"]["limits"]["messages_per_day"] is None
    assert client.delete(f"/api/admin/quotas/user/{anna}", headers=headers).json() == {"removed": True}
    assert client.get("/api/admin/overview", headers=headers).json()["quotas_enabled"] is True


def test_every_collection_with_its_owner_and_groups(app):
    client, services, people = app
    knowledge = services.knowledge
    collection = knowledge.create_collection("Handbook", people["anna"][1])
    knowledge.create_collection("Private notes", people["luca"][1])
    group = client.post("/api/groups", json={"name": "Sales"}).json()["id"]
    knowledge.set_collection_groups(collection["id"], None, {group: "read"})
    found = client.get("/api/admin/collections", headers=people["boss"][0]).json()
    assert found["available"] is True
    rows = {row["name"]: row for row in found["collections"]}
    assert rows["Handbook"]["owner"] == "anna" and rows["Handbook"]["groups"] == [
        {"id": group, "name": "Sales", "access": "read"}]
    assert rows["Private notes"]["groups"] == [] and rows["Private notes"]["member_accounts"] == 0


def test_the_audit_log_of_everyone_filtered_paged_and_exported(app):
    client, services, people = app
    from engine.maintenance.audit_log import AuditLog

    audit = AuditLog(services.database)
    audit.record("run_shell", {"command": "ls"}, "ok", "listed", None, people["anna"][1])
    audit.record("run_shell", {"command": "rm"}, "negato", "=HYPERLINK(\"x\")", None, people["luca"][1])
    audit.record("web_search", {"q": "news"}, "error", "timeout", None, None)
    headers = people["boss"][0]
    page = client.get("/api/admin/audit", params={"action": "run_shell"}, headers=headers).json()
    assert page["total"] == 2 and {row["person"] for row in page["rows"]} == {"anna", "luca"}
    denied = client.get("/api/admin/audit", params={"outcome": "denied"}, headers=headers).json()
    assert [row["outcome"] for row in denied["rows"]] == ["denied"]           # the legacy name too
    owner = client.get("/api/admin/audit", params={"person": "owner"}, headers=headers).json()
    assert [row["action"] for row in owner["rows"]] == ["web_search"] and owner["rows"][0]["person"] == "owner"
    assert client.get("/api/admin/audit", params={"text": "time"}, headers=headers).json()["total"] == 1
    assert client.get("/api/admin/audit", params={"since": "2999-01-01"}, headers=headers).json()["total"] == 0
    assert client.get("/api/admin/audit", params={"until": "2999-01-01", "limit": 1},
                      headers=headers).json()["total"] >= 3
    one = client.get("/api/admin/audit", params={"limit": 1, "offset": 1}, headers=headers).json()
    assert len(one["rows"]) == 1
    choices = client.get("/api/admin/audit/choices", headers=headers).json()
    assert {"action": "run_shell", "count": 2} in choices["actions"] and choices["people"][0]["id"] == "owner"
    exported = client.get("/api/admin/audit.csv", params={"action": "run_shell"}, headers=headers)
    assert exported.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(exported.text.lstrip("﻿"))))
    assert rows[0][:5] == ["created_at", "person", "agent", "action", "outcome"] and len(rows) == 3
    assert any(row[7].startswith("'=HYPERLINK") for row in rows[1:])          # never a formula in a spreadsheet
