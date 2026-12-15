"""
CodiCEBook (the notebook kind) through the real engine: created blank or from an imported .ipynb, kept byte for byte,
saved from its page as a new version, shared with a colleague who opens it and comments on cell 7 (the anchor the page
draws the thread under), its capabilities and role as the page reads them; and the switch interface.notebook that
turns the whole kind off (not offered, refused when created by the API or by the assistant's tool).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.formats import ipynb
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

GROWTH = Path(__file__).resolve().parents[2] / "fixtures" / "notebooks" / "growth.ipynb"


def _user_id(client, headers) -> str:
    return _ok(client.get("/api/auth/me", headers=headers))["user"]["id"]


def _notebook(client, headers) -> dict:
    return _ok(client.post("/api/artifacts", headers=headers, json={
        "title": "Growth", "kind": "notebook", "files": [{"path": "notebook.ipynb", "content": GROWTH.read_text("utf-8")}],
        "description": "Imported from growth.ipynb"}))


def test_create_save_share_and_comment_on_cell_7(isolated_settings):
    with _client() as client:
        assert "notebook" in _ok(client.get("/api/artifacts/kinds"))["kinds"]
        blank = _ok(client.post("/api/artifacts", json={"title": "Analysis", "kind": "notebook"}))
        assert blank["kind"] == "notebook" and blank["capabilities"] == {"comments": True, "storage": True, "viewer": True,
                                                                  "kernel": True}
        source = _ok(client.get(f"/api/artifacts/{blank['id']}/source"))
        assert source["path"] == "notebook.ipynb" and ipynb.parse(source["content"]).data["cells"]

        owner, colleague = _register(client, "lab"), _register(client, "bench")
        made = _notebook(client, owner)
        aid = made["id"]
        assert _ok(client.get(f"/api/artifacts/{aid}/source", headers=owner))["content"] == GROWTH.read_text("utf-8")
        # the page saves a version through the bridge: the edited cell changes, the rest stays byte for byte
        data = ipynb.parse(GROWTH.read_text("utf-8")).data
        data["cells"][2]["source"] = ipynb.source_lines("rate = 0.69\n")
        saved = _ok(client.post(f"/api/artifacts/{aid}/runtime/publish", headers=owner, json={
            "files": {"notebook.ipynb": ipynb.dumps(data)}, "label": "Edited in the page"}))
        assert saved["version"] == 2
        assert _ok(client.get(f"/api/artifacts/{aid}/source", headers=owner))["content"] == ipynb.dumps(data)

        colleague_id = _user_id(client, colleague)
        assert client.get(f"/api/artifacts/{aid}", headers=colleague).status_code == 404       # not shared yet
        _ok(client.put(f"/api/artifacts/{aid}/members/{colleague_id}", json={"role": "commenter"}, headers=owner))
        info = _ok(client.get(f"/api/artifacts/{aid}/runtime/capabilities", headers=colleague))
        assert info["role"] == "commenter" and info["viewer"]["is_owner"] is False        # the page: read only
        cell = data["cells"][6]
        anchor = {"selector": f'[data-cell="{cell["id"]}"]', "label": "Cell 7", "text": ipynb.source_text(cell)[:80]}
        thread = _ok(client.post(f"/api/artifacts/{aid}/runtime/comments", headers=colleague,
                                 json={"body": "Where do these numbers come from?", "anchor": anchor}))
        assert thread["anchor"]["selector"] == '[data-cell="c0000006"]'
        threads = _ok(client.get(f"/api/artifacts/{aid}/runtime/comments", headers=owner))
        assert [(t["anchor"]["label"], t["comments"][0]["body"]) for t in threads] == [
            ("Cell 7", "Where do these numbers come from?")]
        assert client.post(f"/api/artifacts/{aid}/runtime/publish", headers=colleague,
                           json={"files": {"notebook.ipynb": GROWTH.read_text("utf-8")}}).status_code == 403
        _ok(client.put(f"/api/artifacts/{aid}/members/{colleague_id}", json={"role": "editor"}, headers=owner))
        assert _ok(client.get(f"/api/artifacts/{aid}/runtime/capabilities", headers=colleague))["role"] == "editor"


def test_the_switch_turns_the_kind_off(isolated_settings):
    isolated_settings.interface.notebook = False
    with _client() as client:
        assert "notebook" not in _ok(client.get("/api/artifacts/kinds"))["kinds"]
        refused = client.post("/api/artifacts", json={"title": "Analysis", "kind": "notebook"})
        assert refused.status_code == 403 and "interface.notebook" in refused.json()["detail"]
        assert _ok(client.post("/api/artifacts", json={"title": "Notes", "kind": "document"}))["kind"] == "document"


def test_the_assistants_tool_creates_one_unless_switched_off(tmp_path):
    from engine.assistant.artifacts.store import ArtifactStore
    from engine.storage.database import Database
    from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    database = Database(tmp_path / "main.db")
    try:
        interface = SimpleNamespace(notebook=True)
        settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), interface=interface)
        services = SimpleNamespace(database=database, settings=settings,
                                   artifacts=ArtifactStore(database, tmp_path / "artifacts"))
        context = ToolContext(conversation_id="c" * 32, model_name="m", services=services, emit=emit, user_id="u1")
        arguments = {"kind": "notebook", "title": "Growth", "content": GROWTH.read_text("utf-8")}
        made = asyncio.run(ArtifactPublishTool().run(arguments, context))
        assert made.ok, made.output
        stored = services.artifacts.list("u1")
        assert [(row["kind"], row["title"]) for row in stored] == [("notebook", "Growth")]
        interface.notebook = False
        refused = asyncio.run(ArtifactPublishTool().run(arguments, context))
        assert not refused.ok and "CodiCEBook is switched off" in refused.output
    finally:
        database.close()
