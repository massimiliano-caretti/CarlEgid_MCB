"""
The owner's decisions of 2026-11-16 through the real engine: "always allow" per artifact and account (runtime/grants.py,
GET / DELETE /api/artifact-grants, PUT .../runtime/grants/{capability}); "Add a person" offering only the accounts
already known, any other found by its exact name (members.py); embedding without named sites switched off by
migration step 19 (collab.py).
"""

from __future__ import annotations

import json
import sqlite3

from engine.storage import main_migrations
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

PAGE = {"title": "Plan", "kind": "page", "capabilities": {"db": True, "comments": True},
        "files": [{"path": "index.html", "content": "<h1>one</h1>"}]}


def test_always_allow_is_kept_per_artifact_and_account_and_revocable(isolated_settings):
    with _client() as client:
        ada, maxi = _register(client, "ada"), _register(client, "maxi")
        aid = _ok(client.post("/api/artifacts", json=PAGE, headers=ada))["id"]
        url = f"/api/artifacts/{aid}/runtime"
        info = _ok(client.get(f"{url}/capabilities", headers=ada))
        assert info["consent"] == ["db", "comments"] and info["always"] == []
        assert _ok(client.put(f"{url}/grants/db", json={"always": True}, headers=ada)) == {"capability": "db",
                                                                                         "always": True}
        info = _ok(client.get(f"{url}/capabilities", headers=ada))
        assert info["consent"] == ["comments"] and info["always"] == ["db"]
        rows = _ok(client.get("/api/artifact-grants", headers=ada))["grants"]
        assert [(row["artifact_id"], row["title"], row["capability"]) for row in rows] == [(aid, "Plan", "db")]
        assert _ok(client.get("/api/artifact-grants", headers=maxi))["grants"] == []          # per account
        assert client.put(f"{url}/grants/files", json={"always": True}, headers=ada).status_code == 403   # undeclared
        assert _ok(client.delete(f"/api/artifact-grants/{aid}/db", headers=ada))["grants"] == []
        assert _ok(client.get(f"{url}/capabilities", headers=ada))["consent"] == ["db", "comments"]
        deck = _ok(client.post("/api/artifacts", json={"title": "D", "kind": "slides", "files": [
            {"path": "slides.md", "content": "# A\n\n---\n\n# B\n"}]}, headers=ada))
        info = _ok(client.get(f"/api/artifacts/{deck['id']}/runtime/capabilities", headers=ada))
        assert "files" in info["declared"] and info["consent"] == []        # CarlEgid's own kind never asks


def test_add_a_person_offers_the_known_accounts_and_finds_the_others_by_exact_name(isolated_settings):
    with _client() as client:
        ada, maxi, eve = _register(client, "ada"), _register(client, "maxi"), _register(client, "eve")
        maxi_id = _ok(client.get("/api/auth/me", headers=maxi))["user"]["id"]
        first = _ok(client.post("/api/artifacts", json=PAGE, headers=ada))["id"]
        second = _ok(client.post("/api/artifacts", json=PAGE, headers=ada))["id"]
        _ok(client.put(f"/api/artifacts/{first}/members/{maxi_id}", json={"role": "viewer"}, headers=ada))
        people = _ok(client.get(f"/api/artifacts/{second}/members", headers=ada))
        assert [p["user_id"] for p in people["candidates"]] == [maxi_id]          # shared with before: known
        assert _ok(client.get(f"/api/artifacts/{second}/members", params={"find": "ev"}, headers=ada))["found"] == []
        found = _ok(client.get(f"/api/artifacts/{second}/members", params={"find": "Eve"}, headers=ada))["found"]
        assert [p["display_name"] for p in found] == ["eve"]
        theirs = _ok(client.post("/api/artifacts", json=PAGE, headers=maxi))["id"]
        back = _ok(client.get(f"/api/artifacts/{theirs}/members", headers=maxi))["candidates"]
        assert [p["display_name"] for p in back] == ["ada"]                       # ada shared with him: known to him
        assert eve


def test_step_19_turns_off_an_embed_without_sites():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE artifacts (id TEXT PRIMARY KEY, embed INTEGER NOT NULL DEFAULT 0, embed_origins TEXT)")
    connection.executemany("INSERT INTO artifacts VALUES (?, ?, ?)", [
        ("any", 1, None), ("empty", 1, "[]"), ("named", 1, json.dumps(["https://a.example.org"])), ("off", 0, None)])
    main_migrations.artifact_grants(connection)
    rows = dict(connection.execute("SELECT id, embed FROM artifacts").fetchall())
    assert rows == {"any": 0, "empty": 0, "named": 1, "off": 0}
    assert connection.execute("SELECT COUNT(*) FROM artifact_grants").fetchone() == (0,)
