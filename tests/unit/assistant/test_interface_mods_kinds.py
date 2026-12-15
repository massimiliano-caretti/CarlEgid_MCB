"""RG-9, second slice: the panel and command kinds of the interface mods (engine/assistant/interface_mods/)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.assistant.interface_mods import command, panel, store

PAGE = """<!doctype html><html><head><title>Today</title></head><body><ul id="list"></ul>
<script>carlegid.db.list("todos").then((r) => { for (const d of r.documents) {
  const li = document.createElement("li"); li.textContent = d.data.title; list.append(li); } });</script></body></html>"""
PANEL = {"name": "today", "kind": "panel", "version": "1.0", "title": "Today's to-dos", "reads": ["todos"]}
COMMAND = {"name": "standup", "kind": "command", "version": "1", "command": "standup",
           "template": "Write my stand-up for {date} in {language}: {selection}"}


def _settings(tmp_path, on=True):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), interface=SimpleNamespace(mods=on))


def test_builtin_commands_are_read_from_the_slash_menu():
    names = command.builtin_commands()
    assert {"new", "help", "model", "compact", "todo"} <= names and len(names) > 50


@pytest.mark.parametrize("manifest, reason", [
    ({**COMMAND, "command": "help"}, "built-in"),
    ({**COMMAND, "command": "/new"}, "built-in"),
    ({**COMMAND, "command": "Bad Name"}, "command:"),
    ({**COMMAND, "template": ""}, "template"),
    ({**COMMAND, "template": "/new {date}"}, "cannot start with /"),
    ({**COMMAND, "template": "Hello {user}"}, "unknown placeholder {user}"),
    ({**COMMAND, "template": "x" * 4001}, "longer than"),
    ({**PANEL, "reads": ["files"]}, "reads"),
    ({**PANEL, "reads": "todos"}, "reads"),
])
def test_bad_panels_and_commands_are_refused(tmp_path, manifest, reason):
    with pytest.raises(ValueError, match=reason):
        store.save(_settings(tmp_path), None, manifest, html=PAGE)


def test_a_panel_needs_its_page_within_the_size_cap(tmp_path):
    with pytest.raises(ValueError, match="needs its page"):
        store.save(_settings(tmp_path), None, PANEL)
    with pytest.raises(ValueError, match="larger than"):
        store.save(_settings(tmp_path), None, PANEL, html="x" * (panel.MAX_HTML + 1))


def test_save_list_enable_panels_and_commands(tmp_path):
    settings = _settings(tmp_path)
    saved = store.save(settings, "u1", PANEL, html=PAGE)
    assert saved["reads"] == ["todos"] and saved["enabled"] is False
    assert (tmp_path / "u1" / "mods" / "today" / "panel.html").read_text() == PAGE
    store.save(settings, "u1", COMMAND)
    mods = {mod["name"]: mod for mod in store.listing(settings, "u1")}
    assert mods["standup"]["command"] == "standup" and "{selection}" in mods["standup"]["template"]
    assert "html" not in mods["today"]                                       # the page is served, never listed
    with pytest.raises(ValueError, match="already the command of the mod standup"):
        store.save(settings, "u1", {**COMMAND, "name": "other"})
    store.save(settings, "u2", {**COMMAND, "name": "other"})                  # another account: its own names
    with pytest.raises(ValueError, match="kind panel"):
        store.save(settings, "u1", {**COMMAND, "name": "today", "command": "today"})
    for index in range(store.MAX_PANELS):                                    # several panels, up to the cap
        store.save(settings, "u1", {**PANEL, "name": f"p{index}"}, html=PAGE)
        store.set_enabled(settings, "u1", f"p{index}", True)
    with pytest.raises(ValueError, match="at most"):
        store.set_enabled(settings, "u1", "today", True)
    store.set_enabled(settings, "u1", "p0", False)
    assert store.set_enabled(settings, "u1", "today", True)["enabled"] is True
    assert store.set_enabled(settings, "u1", "standup", True)["enabled"] is True
    store.save(settings, "u1", {**PANEL, "version": "1.1"}, html=PAGE + "<!-- v2 -->")
    assert store.get(settings, "u1", "today")["enabled"] is True and store.get(settings, "u1", "today")["version"] == "1.1"


def test_the_panel_page_opens_only_with_its_key(tmp_path):
    settings = _settings(tmp_path)
    store.save(settings, "u1", PANEL, html=PAGE)
    store.save(settings, "u1", COMMAND)
    address = panel.frame_path(settings, "u1", "today", now=1000.0)
    assert address.startswith("/a/_mod/u1/today/@") and address.endswith("/")
    rest = address.removeprefix("/a/_mod/")
    html, scope = panel.page(settings, rest, now=1000.0)
    assert scope == "_mod/u1/today" and 'data-carlegid-bridge="1"' in html and html.index("carlegid-bridge") < html.index("<ul")
    assert (tmp_path / ".interface_mods_key").stat().st_mode & 0o777 == 0o600
    assert panel.page(settings, rest, now=1000.0 + panel.KEY_SECONDS + 2 * panel.KEY_STEP_SECONDS) is None   # expired
    assert panel.page(settings, rest.replace("u1/today", "u2/today")) is None                               # signed
    assert panel.page(settings, rest + "other.js") is None
    assert panel.page(settings, rest.replace("today", "standup")) is None
    standup = panel.frame_path(settings, "u1", "standup").removeprefix("/a/_mod/")
    assert panel.page(settings, standup) is None                                                            # not a panel
    assert panel.page(_settings(tmp_path, on=False), rest, now=1000.0) is None                              # switch off
    assert panel.page(settings, "../../x/@1.2/") is None


def test_todos_are_given_as_the_bridge_answers_a_list():
    answer = panel.todos([{"id": "a1", "title": "Pay the rent", "priority": "high", "due": "2026-12-15",
                           "command": "secret", "user_id": "u1"}, {"title": "no id"}])
    assert answer == {"documents": [{"collection": "todos", "id": "a1", "data": {
        "title": "Pay the rent", "details": None, "priority": "high", "due": "2026-12-15", "due_ts": None,
        "status": None, "created_at": None}}], "next": None}


def test_routes_end_to_end(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.put("/api/interface-mods", json={"manifest": PANEL, "html": PAGE}).status_code == 409
        assert client.get("/a/_mod/owner/today/@1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/").status_code == 404
        isolated_settings.interface.mods = True
        view = client.put("/api/interface-mods", json={"manifest": PANEL, "html": PAGE}).json()
        mod = view["mods"][0]
        assert mod["kind"] == "panel" and mod["reads"] == ["todos"] and mod["frame_url"].startswith("/a/_mod/")
        page = client.get(mod["frame_url"])
        assert page.status_code == 200 and "window.carlegid" not in page.text[:20] and "carlegid-bridge" in page.text
        policy = page.headers["content-security-policy"]
        assert policy.startswith("sandbox allow-scripts") and "allow-same-origin" not in policy
        assert "connect-src 'none'" in policy and "default-src 'none'" in policy and "/a/_mod/" in policy
        assert client.get(mod["frame_url"].replace("today", "other")).status_code == 404
        created = client.post("/api/user-actions", json={"title": "Water the plants"})
        assert created.status_code in (200, 201)
        data = client.get("/api/interface-mods/today/data/todos").json()
        assert "Water the plants" in [document["data"]["title"] for document in data["documents"]]   # (and seeded ones)
        assert all(set(document["data"]) == set(panel.TODO_FIELDS) for document in data["documents"])  # no command
        assert client.get("/api/interface-mods/today/data/files").status_code == 403
        assert client.get("/api/interface-mods/missing/data/todos").status_code == 404
        bad = client.put("/api/interface-mods", json={"manifest": {**COMMAND, "command": "help"}})
        assert bad.status_code == 400 and "built-in" in bad.json()["detail"]
        view = client.put("/api/interface-mods", json={"manifest": COMMAND}).json()
        assert {mod["name"]: mod.get("command") for mod in view["mods"]} == {"standup": "standup", "today": None}
        assert client.get("/api/interface-mods/standup/data/todos").status_code == 403
        assert client.post("/api/interface-mods/today/enable").json()["mods"][1]["enabled"] is True
        assert client.post("/api/interface-mods/standup/enable").status_code == 200
        assert client.delete("/api/interface-mods/today").status_code == 200
        assert client.get(mod["frame_url"]).status_code == 404                # removed: no page any more
