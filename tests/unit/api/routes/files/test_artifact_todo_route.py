"""
POST /api/artifact-todo (engine/api/routes/files/artifact_todo.py) through the real engine, under the response-contract
guard: the owner's "What is left" artifact made from TODO_LIST.md, the same one at the next call (no new version when
nothing changed), the title in the language asked; another account is refused; an install without the file is 404.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from engine.assistant.artifacts import todo_page

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
TODO = "## 1. Work\n\n### 1.1 Base\n\n1. ⬜ A-1 — First\n2. ⚠️ A-2 — Second `code`\n\n## Appendix\n\n- ⬜ Z — no\n"


def test_the_owner_refreshes_his_one_list(isolated_settings, tmp_path, monkeypatch):
    from engine.main import create_app

    todo = tmp_path / "TODO_LIST.md"
    todo.write_text(TODO, encoding="utf-8")
    monkeypatch.setattr(todo_page, "TODO_FILE", todo)
    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        first = local.post("/api/artifact-todo", json={"language": "it"})
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["created"] and body["changed"] and body["items"] == 2
        assert body["artifact"]["kind"] == "tracker" and body["artifact"]["title"] == "Cosa manca a CarlEgid"
        again = local.post("/api/artifact-todo", json={"language": "it"}).json()
        assert again["artifact"]["id"] == body["artifact"]["id"] and not again["changed"]
        assert again["artifact"]["current_version"] == 1
        page = local.get(body["artifact"]["view_url"])
        assert page.status_code == 200 and "Second <code>code</code>" in page.text

        services = app.state.services
        member = services.users.register("member1", "correct-horse-2", "Member")
        network = TestClient(app, client=LAN)
        network.headers["Authorization"] = f"Bearer {services.users.create_session(member['id'])}"
        assert network.post("/api/artifact-todo", json={}).status_code == 403

        monkeypatch.setattr(todo_page, "TODO_FILE", tmp_path / "missing.md")
        missing = local.post("/api/artifact-todo")
        assert missing.status_code == 404 and "TODO_LIST.md" in missing.text
