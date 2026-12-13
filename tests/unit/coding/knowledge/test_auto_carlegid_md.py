"""
CarlEgid.md written by CarlEgid itself (engine/coding/knowledge/auto_init.py, agent.auto_carlegid_md).

Live 2026-11-21 (FACE_TAG): the project notes only suggested the model create CarlEgid.md; qwen3.5:9b built the venv,
pyproject.toml and the package and never did. Now a coding turn that changes a project without one PROPOSES the /init
draft (a pending card with its diff, written only when the user confirms: G1.7, 2026-12-13, never during the turn),
proposes the missing sections of a file CarlEgid wrote on later turns, and never touches the user's file nor a project
that already has CLAUDE.md / AGENTS.md.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.coding.knowledge import auto_init
from engine.coding.knowledge import instruction_lint as il
from engine.coding.knowledge.generation import deterministic_sections


def make_project(root):
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text('"""The package."""\n', encoding="utf-8")
    (root / "pkg" / "core.py").write_text('"""Core."""\n\n\ndef add(a, b):\n    return a + b\n', encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_core.py").write_text("from pkg.core import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
                                                 encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
                                         encoding="utf-8")
    (root / "progetto.md").write_text("# Specifica\n\nL'applicazione FACE_TAG.\n", encoding="utf-8")
    return root


def turn_parts(services, root, changed):
    loop = SimpleNamespace(modified_files=[root / name for name in changed])
    context = SimpleNamespace(project_root=root, agent_label="", user_id=None, conversation_id=None)
    return loop, context


def test_a_new_project_gets_the_draft_with_carlegids_note_and_its_specification(tmp_path):
    root = make_project(tmp_path / "demo")
    current, content = auto_init.auto_content(root, deterministic_sections(root))
    assert current is None and content.startswith(f"# demo\n\n{auto_init.AUTO_NOTE}")
    assert "## Commands" in content and "pytest" in content
    assert "Documents at the root: progetto.md" in content
    (root / "CarlEgid.md").write_text(content, encoding="utf-8")
    assert [f for f in il.lint_project(root) if f.file == "CarlEgid.md"] == []


def test_the_users_file_and_projects_with_other_instructions_are_left_alone(tmp_path):
    root = make_project(tmp_path / "demo")
    (root / "CarlEgid.md").write_text("# Mine\n\nOnly my words.\n", encoding="utf-8")
    assert auto_init.auto_content(root, deterministic_sections(root)) is None
    other = make_project(tmp_path / "other")
    (other / "CLAUDE.md").write_text("Be careful.\n", encoding="utf-8")
    assert auto_init.auto_content(other, deterministic_sections(other)) is None


def test_a_file_carlegid_wrote_gets_the_sections_it_lacks_and_keeps_the_rest(tmp_path):
    root = make_project(tmp_path / "demo")
    mine = f"# demo\n\n{auto_init.AUTO_NOTE}\n\n## Overview\nMy own overview, kept.\n"
    (root / "CarlEgid.md").write_text(mine, encoding="utf-8")
    current, content = auto_init.auto_content(root, deterministic_sections(root))
    assert current == mine and content.startswith(mine.rstrip()) and "## Commands" in content
    (root / "CarlEgid.md").write_text(content, encoding="utf-8")
    assert auto_init.auto_content(root, deterministic_sections(root)) is None          # complete: nothing to add


def test_after_a_coding_turn_the_file_is_proposed_never_written_until_confirmed(services, tmp_path):
    from engine.coding.knowledge.proposals import apply_knowledge_proposal

    root = make_project(tmp_path / "demo").resolve()
    services.settings.agent.auto_carlegid_md = True
    loop, context = turn_parts(services, root, ["pkg/core.py"])
    proposal = asyncio.run(auto_init.write_after_turn(services, loop, context, None))
    assert not (root / "CarlEgid.md").exists()                    # nothing written into the project during the turn
    assert proposal["status"] == "pending" and proposal["target_label"] == "CarlEgid.md"
    assert "+## Commands" in proposal["diff"] and proposal["auto"] and proposal["init"]
    # The same draft is not proposed again on the next turn (no second card)
    assert asyncio.run(auto_init.write_after_turn(services, loop, context, None)) is None
    # Confirmed by the user: written, with CarlEgid's note (later turns may complete it)
    done = apply_knowledge_proposal(services, proposal["id"], context.user_id)
    written = (root / "CarlEgid.md").read_text(encoding="utf-8")
    assert done["status"] == "confirmed" and auto_init.AUTO_NOTE in written and "## Commands" in written
    assert asyncio.run(auto_init.write_after_turn(services, loop, context, None)) is None    # complete: nothing new


def test_a_newer_draft_replaces_the_pending_one(services, tmp_path):
    from engine.memory.proposals import KIND_KNOWLEDGE, PENDING, proposal_store

    root = make_project(tmp_path / "demo").resolve()
    services.settings.agent.auto_carlegid_md = True
    loop, context = turn_parts(services, root, ["pkg/core.py"])
    first = asyncio.run(auto_init.write_after_turn(services, loop, context, None))
    (root / "pkg" / "extra.py").write_text('"""Extra."""\n', encoding="utf-8")
    (root / "README.md").write_text("# demo\n", encoding="utf-8")
    second = asyncio.run(auto_init.write_after_turn(services, loop, context, None))
    assert second is not None                                     # the draft changed: one pending card, the newest
    pending = [p for p in proposal_store(services).list(context.user_id, PENDING, KIND_KNOWLEDGE)
               if p.get("project_root") == str(root)]
    assert [p["id"] for p in pending] == [second["id"]] != [first["id"]]
    assert not (root / "CarlEgid.md").exists()


def test_nothing_is_written_when_off_or_when_the_turn_changed_nothing_in_the_project(services, tmp_path):
    root = make_project(tmp_path / "demo").resolve()
    services.settings.agent.auto_carlegid_md = False
    loop, context = turn_parts(services, root, ["pkg/core.py"])
    assert asyncio.run(auto_init.write_after_turn(services, loop, context, None)) is None
    services.settings.agent.auto_carlegid_md = True
    loop, context = turn_parts(services, root, [])
    assert asyncio.run(auto_init.write_after_turn(services, loop, context, None)) is None
    elsewhere = SimpleNamespace(modified_files=[tmp_path / "outside.py"])
    assert asyncio.run(auto_init.write_after_turn(services, elsewhere, context, None)) is None
    assert not (root / "CarlEgid.md").exists()


def test_a_chat_turn_that_writes_code_proposes_a_carlegid_md(services, tmp_path):
    from tests.unit.agents.loop.test_tools_turns import tool_call
    from tests.unit.security.permissions.test_nodelete_chat_runner import make_project as chat_project, two_turns

    services.settings.agent.auto_carlegid_md = True
    project = chat_project(tmp_path)
    assert not (project / "CarlEgid.md").exists()
    turn_1 = [tool_call("write_file", path="app.py", content="print('hi')\n"), {"message": {"content": "Done."}, "done": True}]
    turn_2 = [{"message": {"content": "Ok."}, "done": True}]
    first, *_ = two_turns(services, project, turn_1, turn_2, tools=("write_file", "read_file"))
    assert (project / "app.py").exists()
    assert not (project / "CarlEgid.md").exists()                 # proposed, not written during the turn
    files = [e.get("file") or (e.get("data") or {}).get("file") or {} for e in first if e["type"] == "attachment"]
    cards = [f for f in files if f.get("kind") == "proposal" and f.get("target_label") == "CarlEgid.md"]
    assert cards, files
    from engine.memory.proposals import proposal_store
    assert proposal_store(services).get(cards[0]["proposal_id"])["status"] == "pending"
