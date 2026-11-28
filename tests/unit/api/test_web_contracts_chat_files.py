"""
The chat, file and project routes typed by AR-13 wave 4 that the other tests do not reach (the busy / working
indicators, answer feedback, the worktree's merge and discard, a painted image edit, the toolbox catalog, the project
members, the proposal list, the project knowledge): called through the real engine under the response-contract guard
(tests/support/response_contract_guard.py), so a model that would change an answer, or an answer its model rejects,
fails the test at teardown.
"""

from __future__ import annotations

import shutil

import pytest
from fastapi.testclient import TestClient


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def _client():
    from engine.main import create_app

    return TestClient(create_app(), client=("127.0.0.1", 50000))        # the owner, from this computer


def test_working_indicators_and_feedback_answer_unchanged(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        services.conversations.add_message(chat, "user", "hello")
        answer = services.conversations.add_message(chat, "assistant", "hi")
        assert _ok(client.get("/api/chat-active")) == {"conversation_ids": []}
        assert _ok(client.get(f"/api/chat/{chat}/busy")) == {"busy": False}
        assert _ok(client.get("/api/chat-interrupted")) == {"conversations": []}
        assert _ok(client.post(f"/api/messages/{answer['id']}/feedback", json={"rating": "up"})) == {"ok": True}


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_worktree_merge_and_discard_answer_unchanged(isolated_settings, tmp_path):
    from engine.coding.workspace import chat_worktree
    from tests.unit.coding.workspace.test_project_worktree_mode import make_repo

    repo = make_repo(tmp_path)
    with _client() as client:
        services = client.app.state.services
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        services.conversations.update_conversation(chat, code_folder=str(repo))
        assert _ok(client.post(f"/api/conversations/{chat}/worktree"))["active"] is True
        (chat_worktree.current(services, chat).path / "app.py").write_text("print('v2')\n")
        merged = _ok(client.post(f"/api/conversations/{chat}/worktree/merge", json={"confirm": True}))
        assert merged["state"]["active"] is True and (repo / "app.py").read_text() == "print('v2')\n"
        discarded = _ok(client.post(f"/api/conversations/{chat}/worktree/discard", json={"confirm": True}))
        assert discarded["state"]["active"] is False


def test_painted_image_edit_answers_unchanged(isolated_settings, monkeypatch, tmp_path):
    from engine.api.routes.files import images as routes_images
    from engine.tools.framework.base import ToolResult

    edited = tmp_path / "edited.png"
    edited.write_bytes(b"\x89PNG\r\n\x1a\n")

    async def drawn(services, context, name, arguments, origin, tool=None):    # the image model, offline
        return ToolResult(output="done", files=[edited])

    async def english(services, instruction):
        return instruction

    monkeypatch.setattr(routes_images, "invoke_tool", drawn)
    monkeypatch.setattr(routes_images, "english_prompt", english)
    with _client() as client:
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        image = _ok(client.post("/api/files/upload", data={"conversation_id": chat},
                                files={"file": ("cat.png", b"\x89PNG\r\n\x1a\n", "image/png")}))
        result = _ok(client.post("/api/images/edit", data={"file_id": image["id"], "instruction": "a red hat"},
                                 files={"mask": ("mask.png", b"\x89PNG\r\n\x1a\n", "image/png")}))
        assert result["message"]["role"] == "assistant" and len(result["files"]) == 1


def test_toolbox_catalog_and_project_members_answer_unchanged(isolated_settings):
    with _client() as client:
        catalog = _ok(client.get("/api/projects/toolbox/catalog"))
        assert catalog["presets"] and "mcp" in catalog["groups"]
        project = _ok(client.post("/api/projects", json={"name": "Shared"}))
        assert _ok(client.get(f"/api/projects/{project['id']}/members")) == []


def test_proposal_list_and_project_knowledge_answer_unchanged(isolated_settings, tmp_path):
    folder = tmp_path / "proj"
    folder.mkdir()
    with _client() as client:
        services = client.app.state.services
        assert _ok(client.get("/api/proposals?status=all")) == []
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        services.conversations.update_conversation(chat, code_folder=str(folder))
        knowledge = _ok(client.get("/api/projects/knowledge", params={"conversation_id": chat}))
        assert knowledge["text"] == "" and knowledge["project_root"] == str(folder.resolve())
