"""
"Shared with you" and the home page's calls through the real engine, under the response-contract guard: the kinds,
another account's shared artifact opened by its link (POST /api/artifacts/shared) and listed in scope with_me /
everything with its owner, forgotten, dropped when the owner rotates the link; a capabilities-only publish (the
"Connect a connector" dialog); a selection page of a text kind carries the "Ask CarlEgid" button; the chat body
accepts artifact_id / artifact_selection.
"""

from __future__ import annotations

from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

DOC = {"title": "Team notes", "kind": "document", "files": [{"path": "index.md", "content": "# Notes\n"}]}


def test_shared_with_you_through_the_api(isolated_settings):
    with _client() as client:
        assert "document" in _ok(client.get("/api/artifacts/kinds"))["kinds"]
        ada, max_ = _register(client, "ada"), _register(client, "maxi")
        made = _ok(client.post("/api/artifacts", json=DOC, headers=ada))
        link = _ok(client.post(f"/api/artifacts/{made['id']}/share", json={"visibility": "shared"}, headers=ada))["share_url"]
        opened = _ok(client.post("/api/artifacts/shared", json={"link": f"https://pc:8781{link}"}, headers=max_))
        assert opened["shared_with_me"] is True and opened["owner_name"] == "ada" and opened["frame_url"] == link
        listed = _ok(client.get("/api/artifacts", params={"scope": "everything"}, headers=max_))["artifacts"]
        assert [(item["id"], item["is_owner"]) for item in listed] == [(made["id"], False)]
        assert _ok(client.get("/api/artifacts", params={"scope": "mine"}, headers=max_))["artifacts"] == []
        assert client.get(f"/api/artifacts/{made['id']}", headers=max_).status_code == 404      # the record: owner only
        assert _ok(client.delete(f"/api/artifacts/shared/{made['id']}", headers=max_)) == {"forgotten": True}
        assert _ok(client.get("/api/artifacts", params={"scope": "with_me"}, headers=max_))["artifacts"] == []
        _ok(client.post("/api/artifacts/shared", json={"link": link}, headers=max_))
        _ok(client.post(f"/api/artifacts/{made['id']}/share", json={"visibility": "shared", "rotate": True}, headers=ada))
        assert _ok(client.get("/api/artifacts", params={"scope": "with_me"}, headers=max_))["artifacts"] == []
        assert client.post("/api/artifacts/shared", json={"link": link}, headers=max_).status_code == 404
        assert client.post("/api/artifacts/shared", json={"link": "nope"}, headers=max_).status_code == 400


def test_capabilities_only_publish_and_the_selection_button(isolated_settings):
    with _client() as client:
        made = _ok(client.post("/api/artifacts", json=DOC))
        updated = _ok(client.put(f"/api/artifacts/{made['id']}", json={
            "files": [], "capabilities": {"connectors": ["todoist"]}, "label": "Connected"}))
        assert updated["capabilities"] == {"files": True, "connectors": ["todoist"]} and updated["current_version"] == 2   # a document declares files (pictures)
        page = client.get(updated["view_url"])
        assert page.status_code == 200 and "carlegid-ask" in page.text and "connectors.call" in page.text
        design = _ok(client.post("/api/artifacts", json={"title": "Canvas", "kind": "design",
                                                         "files": [{"path": "design.json", "content": '{"shapes": []}'}]}))
        assert "__carlegidSelection" not in client.get(design["view_url"]).text      # a canvas: no selection button
