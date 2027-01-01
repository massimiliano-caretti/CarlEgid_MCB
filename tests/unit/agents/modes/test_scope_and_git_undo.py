"""
Intent Contract wave 2:
  - P16 scope guard tied to the goal: files changed outside the goal are an informational note (never unmet, never
    sent back to fix); today's blocking scope requirement ("don't touch anything else") is unchanged; without a
    contract nothing changes;
  - git undo per turn: a later turn without edits (same restore-point number) gets its own git snapshot, so undoing
    its commands restores only that turn's command effects; refs of older versions stay readable.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from engine.agents.intent.contract import IntentContract
from engine.agents.modes.requirements import (MET, SCOPE, UNMET, TurnFacts, check_requirements, deterministic_requirements,
                                        goal_scope_notes, unrelated_to_goal)
from engine.tools.framework.base import ToolContext


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# P16: related / unrelated classification
# --------------------------------------------------------------------------- #

def test_related_files_are_named_refs_tests_and_same_package():
    changed = ["engine/parser.py", "engine/lexer.py", "tests/test_parser.py", "tests/test_other.py",
               "web/app.js", "docs/notes.md", "README.md", "src/loc.py"]
    unrelated = unrelated_to_goal(changed, named=["parser.py"], related=["src/loc.py"])
    # parser.py named; lexer.py same package as the named file; test_parser.py tests a related module;
    # loc.py among the localization / related files of the turn
    assert unrelated == ["tests/test_other.py", "web/app.js", "docs/notes.md", "README.md"]


def test_test_files_of_other_naming_styles_and_no_anchor():
    changed = ["pkg/parser.go", "pkg/parser_test.go", "ui/parser.spec.ts", "ui/view.test.ts"]
    assert unrelated_to_goal(changed, named=["pkg/parser.go"]) == ["ui/view.test.ts"]
    assert unrelated_to_goal(changed, named=[], related=[]) == []                 # nothing to judge against
    assert unrelated_to_goal([], named=["a.py"]) == []


def test_project_root_is_not_a_package_directory():
    assert unrelated_to_goal(["main.py", "setup.py"], named=["main.py"]) == ["setup.py"]


def test_contract_refs_count_as_named():
    requirements = deterministic_requirements("Fix the crash when the date is empty.")
    contract = IntentContract(goal="fix the crash in utils/dates.py", action="modify",
                              context_refs=["engine/config.py", "the function parse_date in engine/io.py"])
    facts = TurnFacts(changed_files=["utils/dates.py", "engine/config.py", "engine/io.py", "web/extra.js"],
                      contract=contract)
    assert goal_scope_notes(requirements, facts) == ["web/extra.js"]


# --------------------------------------------------------------------------- #
# P16: informational only, blocking scope untouched, nothing without a contract
# --------------------------------------------------------------------------- #

def test_goal_scope_note_is_informational_only():
    requirements = deterministic_requirements("Fix the bug in parser.py.")
    contract = IntentContract(goal="fix the bug in parser.py", action="modify", requirements=requirements)
    facts = TurnFacts(changed_files=["engine/parser.py", "web/style.css"], contract=contract)
    unmet = run(check_requirements(requirements, facts))
    assert unmet == [] and requirements.unmet() == []                             # never blocking
    assert all(item.status != UNMET for item in requirements.items)
    assert requirements.scope_notes == ["web/style.css"]
    card = requirements.card("requirements-1")
    assert card["notes"][0]["key"].startswith("Also changed, apparently unrelated to the goal")
    assert card["notes"][0]["params"] == {"files": "web/style.css"}
    assert requirements.note_lines() == [card["notes"][0]["text"]]
    assert requirements.correction_lines() == []                                  # not a correction of the answer
    assert requirements.fix_lines() == []                                         # never sent back to fix
    assert "scope_notes" not in requirements.to_state()                           # state format unchanged


def test_without_a_contract_nothing_changes():
    requirements = deterministic_requirements("Fix the bug in parser.py.")
    facts = TurnFacts(changed_files=["engine/parser.py", "web/style.css"])
    run(check_requirements(requirements, facts))
    assert requirements.scope_notes == []
    card = requirements.card("requirements-1")
    assert set(card) == {"id", "kind", "name", "items"}                           # same card as before
    assert requirements.note_lines() == []


def test_blocking_scope_requirement_is_unchanged():
    request = "Fix the bug in parser.py and don't touch anything else."
    requirements = deterministic_requirements(request)
    scope = [item for item in requirements.items if item.kind == SCOPE]
    assert scope
    facts = TurnFacts(changed_files=["engine/parser.py", "engine/lexer.py"], contract=IntentContract(goal="fix"))
    unmet = run(check_requirements(requirements, facts))
    assert scope[0].status == UNMET and scope[0] in unmet
    assert scope[0].evidence.key == "Files changed outside the request: {files}"
    assert scope[0].evidence.params == {"files": "engine/lexer.py"}
    assert requirements.scope_notes == []                                         # the blocking check already covers it
    ok = deterministic_requirements(request)
    run(check_requirements(ok, TurnFacts(changed_files=["engine/parser.py"], contract=IntentContract(goal="fix"))))
    assert [item.status for item in ok.items if item.kind == SCOPE] == [MET]


def test_note_is_recomputed_at_every_check():
    requirements = deterministic_requirements("Fix the bug in parser.py.")
    contract = IntentContract(goal="fix")
    run(check_requirements(requirements, TurnFacts(changed_files=["parser.py", "x/other.py"], contract=contract)))
    assert requirements.scope_notes == ["x/other.py"]
    run(check_requirements(requirements, TurnFacts(changed_files=["parser.py"], contract=contract)))
    assert requirements.scope_notes == [] and "notes" not in requirements.card("r")


# --------------------------------------------------------------------------- #
# Git undo: one snapshot per turn
# --------------------------------------------------------------------------- #

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "PATH": "/usr/bin:/bin"}


def git_project(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    env = {**GIT_ENV, "HOME": str(root)}
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=env)
    (root / "a.txt").write_text("a0\n")
    (root / "b.txt").write_text("b0\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True, env=env)
    return root


def test_each_turn_gets_its_own_git_snapshot_and_undo_restores_only_the_last(services, tmp_path):
    from engine.coding.workspace import command_snapshot as cs
    from engine.tools.code.project import UndoChangesTool

    root = git_project(tmp_path)
    chat = services.conversations.create_conversation()

    async def emit(event):
        pass
    context = ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit, project_root=root)
    store = services.checkpoints
    # Turn 1: no edits, a command changes a.txt
    first_number = store.begin(chat["id"], "turn one")
    first = cs.snapshot_before_commands(context)
    assert first is not None and first["token"] == store.turn_token(chat["id"])
    assert first["ref"].endswith(f"{first['turn']}-{first['token']}")
    assert cs.snapshot_before_commands(context) is None                          # once per turn
    (root / "a.txt").write_text("a1 by turn one\n")
    # Turn 2: still no edits (same restore-point number), a command changes b.txt and creates c.txt
    assert store.begin(chat["id"], "turn two") == first_number
    second = cs.snapshot_before_commands(context)
    assert second is not None and second["ref"] != first["ref"] and second["turn"] == first["turn"]
    (root / "b.txt").write_text("b1 by turn two\n")
    (root / "c.txt").write_text("new\n")
    assert cs.differences(second) == [("M", "b.txt"), ("A", "c.txt")]
    assert [s["ref"] for s in store.snapshots(chat["id"])] == [second["ref"], first["ref"]]

    async def confirm(conversation_id, tool_name, arguments, summary, preview, emit):
        return "confirmed"
    services.permissions.confirm_destructive = confirm
    result = run(UndoChangesTool().run({"action": "undo_commands"}, context))
    assert result.ok
    assert (root / "a.txt").read_text() == "a1 by turn one\n"                    # turn one's effect stays
    assert (root / "b.txt").read_text() == "b0\n" and not (root / "c.txt").exists()
    assert cs.differences(first) == [("M", "a.txt")]                             # turn one is still undoable
    cs.restore(first)
    assert (root / "a.txt").read_text() == "a0\n"


def test_old_refs_without_a_token_stay_readable(services, tmp_path):
    from engine.coding.workspace import command_snapshot as cs

    root = git_project(tmp_path)
    old = cs.take_snapshot(root, "chat", "3")                                    # ref of the previous versions
    assert old["ref"] == "refs/carlegid/chat/3" and "token" not in old
    assert cs.take_snapshot(root, "chat", "3") is None
    new = cs.take_snapshot(root, "chat", "3", token="abc123")                    # same turn number, another turn
    assert new["ref"] == "refs/carlegid/chat/3-abc123"
    (root / "a.txt").write_text("changed\n")
    assert cs.differences(old) == [("M", "a.txt")] == cs.differences(new)
    cs.restore(old)
    assert (root / "a.txt").read_text() == "a0\n"
