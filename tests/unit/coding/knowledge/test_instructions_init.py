"""
"/init": a draft CarlEgid.md from the project (engine/coding/knowledge/init_draft.py, POST /api/projects/init):

  - the draft names the detected commands, layout and conventions, stays under the notes cap and names only files
    that exist (the instruction lint finds nothing in it);
  - nothing is written before the user confirms the proposal; an existing CarlEgid.md is never replaced: only the
    sections it lacks are appended, the user's text byte for byte; when it lacks none there is no proposal;
  - a CarlEgid.md changed after the proposal is not overwritten (the confirm is refused);
  - the route is owner-only (a network user gets 403) and validates a given folder like an opened project.
"""

from __future__ import annotations

import re
import asyncio
import json

from fastapi.testclient import TestClient

from engine.coding.knowledge import init_draft
from engine.coding.knowledge import instruction_lint as il

LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.50", 50000)


def make_project(root):
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text('"""The package."""\n', encoding="utf-8")
    (root / "pkg" / "core.py").write_text('"""Core logic."""\n\n\ndef add(a, b):\n    return a + b\n', encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_core.py").write_text("from pkg.core import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
                                                 encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
                                         '[tool.ruff]\nline-length = 100\n', encoding="utf-8")
    (root / "CLAUDE.md").write_text("Be careful.\n", encoding="utf-8")
    return root


def test_new_draft_has_the_sections_and_mentions_only_what_exists(tmp_path):
    from engine.coding.knowledge.generation import deterministic_sections
    from engine.coding.workspace.project import MAX_NOTES_CHARS

    root = make_project(tmp_path / "demo")
    current, draft = init_draft.init_content(root, deterministic_sections(root))
    assert current is None and draft.startswith("# demo\n\n<!-- Draft written by /init")
    for heading in ("## Overview", "## Commands", "## Layout"):
        assert heading in draft
    assert "pytest" in draft and "Other instruction files: CLAUDE.md" in draft
    assert len(draft) <= MAX_NOTES_CHARS
    assert not (root / "CarlEgid.md").exists()                        # nothing written
    (root / "CarlEgid.md").write_text(draft, encoding="utf-8")
    assert [f for f in il.lint_project(root) if f.file == "CarlEgid.md"] == []


def test_existing_file_keeps_its_text_and_gets_only_missing_sections(tmp_path):
    from engine.coding.knowledge.generation import deterministic_sections

    root = make_project(tmp_path / "demo")
    mine = "# My notes\n\n## Commands\n- tests: `pytest -q` (mine)\n\nKeep this paragraph exactly.\n"
    (root / "CarlEgid.md").write_text(mine, encoding="utf-8")
    generated = deterministic_sections(root)
    current, updated = init_draft.init_content(root, generated)
    assert current == mine and updated.startswith(mine.rstrip())
    added = updated[len(mine.rstrip()):]
    assert "## Commands" not in added and "## Overview" in added and "Sections added by /init" in added
    # Every section already there (any alias): nothing to propose
    full = mine + "\n## Overview\nx\n## Architecture\ny\n## Style\nz\n## Key modules\nw\n"
    (root / "CarlEgid.md").write_text(full, encoding="utf-8")
    assert init_draft.init_content(root, generated) == (full, full)


def test_proposal_is_written_only_on_confirm_and_never_over_a_changed_file(services, tmp_path):
    from engine.coding.turn.project_knowledge import KnowledgeError, apply_knowledge_proposal

    root = make_project(tmp_path / "demo")

    proposal = asyncio.run(init_draft.propose_init(services, root, None, None))
    assert proposal["init"] and proposal["created"] and proposal["diff"].startswith("--- /dev/null")
    assert not (root / "CarlEgid.md").exists()
    apply_knowledge_proposal(services, proposal["id"], None)
    written = (root / "CarlEgid.md").read_text(encoding="utf-8")
    assert written == proposal["new_content"]
    assert asyncio.run(init_draft.propose_init(services, root, None, None)) is None      # already complete

    (root / "CarlEgid.md").write_text("# Mine\nOnly this.\n", encoding="utf-8")
    second = asyncio.run(init_draft.propose_init(services, root, None, None))
    assert not second["created"] and "+# Mine" not in second["diff"]                # the user's lines kept, not re-added
    (root / "CarlEgid.md").write_text("# Mine\nChanged meanwhile.\n", encoding="utf-8")
    try:
        apply_knowledge_proposal(services, second["id"], None)
        raise AssertionError("a changed CarlEgid.md must not be overwritten")
    except KnowledgeError:
        pass
    assert (root / "CarlEgid.md").read_text(encoding="utf-8") == "# Mine\nChanged meanwhile.\n"


def test_knowledge_generation_does_not_withdraw_a_pending_init_draft(services, tmp_path):
    """A refresh of the knowledge base (section "all" too) must not withdraw the /init draft of CarlEgid.md."""
    from engine.coding.turn.project_knowledge import propose_generation
    from engine.memory.proposals import KIND_KNOWLEDGE, PENDING, proposal_store

    root = make_project(tmp_path / "demo")
    draft = asyncio.run(init_draft.propose_init(services, root, None, None))
    generation = asyncio.run(propose_generation(services, root, None, None))
    assert draft is not None and generation is not None
    pending = {item["id"] for item in proposal_store(services).list(None, PENDING, KIND_KNOWLEDGE)}
    assert {draft["id"], generation["id"]} <= pending


def test_route_is_owner_only_and_validates_the_folder(isolated_settings, tmp_path):
    from engine.main import create_app

    root = make_project(tmp_path / "demo")
    application = create_app()
    with TestClient(application, client=LOCAL) as api:
        services = application.state.services
        chat = services.conversations.create_conversation()
        assert api.post("/api/projects/init", json={"conversation_id": chat["id"]}).status_code == 404   # no project
        services.conversations.update_conversation(chat["id"], code_folder=str(root))
        data = api.post("/api/projects/init", json={"conversation_id": chat["id"]}).json()
        assert data["exists"] is False and data["proposal"]["init"] is True
        assert "new_content" not in data["proposal"] and "## Commands" in data["proposal"]["diff"]
        assert not (root / "CarlEgid.md").exists()
        confirmed = api.post(f"/api/proposals/{data['proposal']['id']}/confirm", json={})
        assert confirmed.status_code == 200 and (root / "CarlEgid.md").is_file()
        by_path = api.post("/api/projects/init", json={"path": str(root)}).json()
        assert by_path["exists"] is True and by_path["proposal"] is None
        assert api.post("/api/projects/init", json={"path": "/etc"}).status_code == 400
        assert "init" in api.get("/api/editor/capabilities").json()["features"]
    with TestClient(application, client=REMOTE) as remote:
        assert remote.post("/api/projects/init", json={"path": str(root)}).status_code in (401, 403)


def test_slash_and_vscode_entries_exist():
    from pathlib import Path

    base = Path(__file__).resolve().parents[4]
    slash = (base / "interface/js/components/slash_commands.js").read_text(encoding="utf-8")
    assert 'id: "init"' in slash and "openInitDraft(controller.client)" in slash
    manifest = json.loads((base / "integrations/vscode-carlegid/package.json").read_text(encoding="utf-8"))
    assert any(c["command"] == "carlegid.initProject" for c in manifest["contributes"]["commands"])
    panel = (base / "integrations/vscode-carlegid/src/chat_panel.js").read_text(encoding="utf-8")
    assert re.search(r'["\s{,]initProject"?\s*:', panel) and "carlegid.initProject" in panel   # the webview's command table
