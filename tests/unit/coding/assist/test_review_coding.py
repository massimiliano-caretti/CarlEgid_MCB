"""
Coding-agent review fixes:

  - the CODING_MODE / LEAN_CODING_MODE EDIT step names the tools of the chat's sticky edit format (a block-format
    chat has no multi_edit); a diff-format chat or no format: the text byte-identical;
  - test_runner.plan_tests: pytest wins in a Python project even when package.json has a test script;
  - .clinerules is an instruction file of the coding turns (Cline parity), layered like CLAUDE.md;
  - the dead code is gone.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from engine.agents.prompts import prompts as P
from engine.coding.strategies import test_runner as TR
from engine.coding.assist.edit_format import BLOCK, DIFF, FORMAT_TOOLS
from engine.coding.workspace.project import project_notes_with_files

# --------------------------------------------------------------------------- #
# EDIT step from the sticky edit format
# --------------------------------------------------------------------------- #


def prompt(tmp_path, edit_tools=(), lean=False):
    context = P.PromptContext(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path,
                              computer_access=True, coding_task=True, lean=lean, edit_tools=edit_tools)
    return P.build_orchestrator_prompt(context).stable


@pytest.mark.parametrize("lean", [False, True])
def test_diff_format_or_no_format_is_byte_identical(tmp_path, lean):
    plain = prompt(tmp_path, lean=lean)
    assert prompt(tmp_path, FORMAT_TOOLS[DIFF], lean=lean) == plain
    assert "edit_file / multi_edit" in plain


@pytest.mark.parametrize("lean", [False, True])
def test_block_format_never_names_multi_edit(tmp_path, lean):
    block = prompt(tmp_path, FORMAT_TOOLS[BLOCK], lean=lean)
    assert "multi_edit" not in block and "replace_symbol (a whole function or class)" in block
    # Only the EDIT step changes
    assert block.replace(P.with_edit_tools(P.EDIT_TOOLS_TEXT, FORMAT_TOOLS[BLOCK]), P.EDIT_TOOLS_TEXT) \
        == prompt(tmp_path, lean=lean)
    # A format with only edit_file (custom) names edit_file alone
    assert P.with_edit_tools("EDIT with edit_file / multi_edit", ("edit_file",)) == "EDIT with edit_file"


def test_chat_runner_block_format_chat_gets_no_multi_edit_over_two_turns(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, call, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    turns = []
    for message in (FIRST, "Now add a docstring to average in calc.py"):
        fake.scripts = [call("read_file", path="calc.py"), {"message": {"content": "Done."}, "done": True}]
        start = len(fake.calls)
        asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="off"))))
        turns.append(fake.calls[start:])
    chosen = services.tool_selector.edit_format_for(conversation["id"], lambda: None)
    assert chosen.name == BLOCK and "multi_edit" not in chosen.tools
    systems = [str(r[0]["content"]) for requests in turns for r in requests if r and r[0].get("role") == "system"]
    assert len(systems) >= 4
    assert all("## Coding mode" in s and "multi_edit" not in s for s in systems)
    for requests in turns:                                   # prompt-cache contract: one stable prompt per turn
        assert len({str(r[0]["content"]) for r in requests if r and r[0].get("role") == "system"}) == 1


# --------------------------------------------------------------------------- #
# pytest wins in a Python project
# --------------------------------------------------------------------------- #

def project_with(tmp_path, files):
    root = tmp_path / "proj"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def npm_installed(monkeypatch):
    real = TR.shutil.which
    monkeypatch.setattr(TR.shutil, "which", lambda name: "/usr/bin/npm" if name == "npm" else real(name))


PACKAGE = '{"name": "docs", "scripts": {"test": "jest"}}'


def test_python_project_with_a_package_json_test_script_runs_pytest(tmp_path, npm_installed):
    root = project_with(tmp_path, {"pyproject.toml": "[project]\nname = 'x'\n", "package.json": PACKAGE,
                                   "tests/test_calc.py": "def test_ok():\n    assert True\n"})
    plan = TR.plan_tests(root, "", "python", root / "junit.xml")
    assert plan.framework == "pytest"
    assert TR.plan_tests(root, "tests/test_calc.py", "python", root / "junit.xml").framework == "pytest"
    # A JavaScript / TypeScript target still goes to npm
    assert TR.plan_tests(root, "web/app.test.js", "python", root / "junit.xml").framework == "npm"
    assert TR.plan_tests(root, "src/ui.spec.ts", "python", root / "junit.xml").framework == "npm"


def test_js_project_with_a_stray_python_test_keeps_npm(tmp_path, npm_installed):
    root = project_with(tmp_path, {"package.json": PACKAGE, "scripts/test_release.py": "def test_x():\n    pass\n",
                                   "test_tool.py": "def test_x():\n    pass\n"})
    assert TR.plan_tests(root, "", "python", root / "junit.xml").framework == "npm"


def test_python_project_without_package_json_is_unchanged(tmp_path, npm_installed):
    root = project_with(tmp_path, {"setup.py": "", "test_calc.py": "def test_ok():\n    assert True\n"})
    assert TR.plan_tests(root, "", "python", root / "junit.xml").framework == "pytest"
    js = project_with(tmp_path / "js", {"package.json": PACKAGE})
    assert TR.plan_tests(js, "", "python", js / "junit.xml").framework == "npm"


# --------------------------------------------------------------------------- #
# .clinerules
# --------------------------------------------------------------------------- #

CLINE_RULE = "Cline rule: always add type hints to new functions."


def test_clinerules_alone_is_the_main_notes_file(tmp_path):
    root = project_with(tmp_path, {".clinerules": f"{CLINE_RULE}\n@docs/extra.md\n", "docs/extra.md": "IMPORTED\n"})
    section, files = project_notes_with_files(root)
    assert files == [".clinerules"] and CLINE_RULE in section and "### Project notes (.clinerules)" in section
    assert "IMPORTED" not in section                       # an editor rule file has no @path imports


def test_clinerules_is_a_lower_priority_source_next_to_carlegid_md(tmp_path):
    root = project_with(tmp_path, {"CarlEgid.md": "Main rules.\n", ".clinerules": CLINE_RULE + "\n",
                                   "CLAUDE.md": "Claude rules that are long enough to be kept as a source.\n"})
    section, files = project_notes_with_files(root)
    assert files == ["CarlEgid.md", "CLAUDE.md", ".clinerules"]
    assert section.index("Main rules.") < section.index("#### CLAUDE.md") < section.index("#### .clinerules")
    assert CLINE_RULE in section


def test_clinerules_in_a_subfolder_and_linked_outside(tmp_path):
    from engine.coding.knowledge import instruction_lint as il
    from engine.coding.turn.project_knowledge import resolve_folder_instructions

    root = project_with(tmp_path, {"pkg/.clinerules": CLINE_RULE + "\n", "pkg/mod.py": "x = 1\n",
                                   ".clinerules": "See `missing/file.py`.\n"})
    sources = resolve_folder_instructions(root, root / "pkg" / "mod.py", include_root=False)
    assert [s.path for s in sources] == ["pkg/.clinerules"] and sources[0].priority == 1
    assert root / ".clinerules" in il.instruction_files(root)
    assert any(f.file == ".clinerules" and f.kind == il.MISSING_PATH for f in il.lint_project(root))
    secret = tmp_path / "secret.txt"
    secret.write_text("PRIVATE\n", encoding="utf-8")
    (root / ".clinerules").unlink()
    os.symlink(secret, root / ".clinerules")
    section, files = project_notes_with_files(root)
    assert "PRIVATE" not in section and ".clinerules" not in files


def test_clinerules_reaches_only_the_coding_turns(services, tmp_path):
    from tests.unit.coding.workspace.test_layers_chat_notes import (ANSWER, CODE_MESSAGE, HARDWARE, chat, instruction_decisions,
                                                   setup, turn)

    project, runner, fake, _ = setup(services, tmp_path)
    (project / ".clinerules").write_text(CLINE_RULE + "\n", encoding="utf-8")
    conversation = chat(services, project)
    coding = turn(runner, fake, conversation, CODE_MESSAGE, [ANSWER])
    talk = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    assert CLINE_RULE in str(coding[0][0]["content"])
    assert not any(CLINE_RULE in str(m.get("content")) for r in talk for m in r)
    files = [d[0]["files"] for d in instruction_decisions(runner, conversation["id"])]
    assert files == [[".clinerules"], []]


# --------------------------------------------------------------------------- #
# Dead code removed
# --------------------------------------------------------------------------- #

def test_dead_code_is_gone():
    from engine.agents.loop import agent_loop
    from engine.agents.loop import common
    from engine.coding.strategies import code_verifier

    assert not hasattr(common, "attach_turn_note") and not hasattr(agent_loop, "attach_turn_note")
    assert "lessons_section" not in P.PromptContext.__dataclass_fields__
    assert not hasattr(code_verifier, "fix_note") and not hasattr(code_verifier, "FIX_NOTE")
