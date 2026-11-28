"""
Edit-time project lint and formatting (engine/coding/analysis/edit_lint.py; coding review 2026-10-12 item 14, R1 B2
and B7): the project's own lint rules on the lines written in the turn, right in the edit tool's result; the
critical-only pass byte-identical without a project configuration or with agent.edit_lint = critical; the project's
formatter on the turn's hunks right after each write; the evidence record and the settings.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest
import yaml

from engine.coding.analysis import diagnostics, edit_lint
from engine.coding.analysis.edit_lint import NOTE_PROBLEMS, lint_note, project_tools, ruff_configured
from engine.coding.verification.static_checks import Problem
from engine.tools.files.edit import EditFileTool
from engine.tools.files.files import ReadFileTool, WriteFileTool

PROJECT_ROOT = Path(__file__).resolve().parents[4]
RUFF = Path(sys.executable).parent / "ruff"
needs_ruff = pytest.mark.skipif(not RUFF.is_file(), reason="ruff is not installed next to the interpreter")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="shell-script fake tools")
RUFF_RULES = 'line-length = 60\n\n[lint]\nselect = ["E", "F"]\n'
LEGACY = "import os\nlegacy = '" + "x" * 70 + "'\n\n\ndef f():\n    return 1\n"


def make_context(services, project_root):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def project_with(tmp_path: Path, name: str, files: dict[str, str]) -> Path:
    root = tmp_path / name
    root.mkdir()
    for relative, text in files.items():
        (root / relative).write_text(text, encoding="utf-8")
    return root


def edit(context, path: str, old: str, new: str):
    assert run(ReadFileTool(), {"path": path}, context).ok
    return run(EditFileTool(), {"path": path, "old_text": old, "new_text": new}, context)


@pytest.fixture(autouse=True)
def _fresh_detection():
    edit_lint.forget_cache()
    yield
    edit_lint.forget_cache()


# --------------------------------------------------------------------------- #
# Project lint on the changed lines
# --------------------------------------------------------------------------- #

@needs_ruff
def test_project_ruff_rules_report_only_the_lines_written(services, tmp_path):
    services.settings.agent.format_on_edit = False
    project = project_with(tmp_path, "proj", {"ruff.toml": RUFF_RULES, "m.py": LEGACY})
    context = make_context(services, project)
    long_line = "    value = '" + "y" * 70 + "'\n"
    result = edit(context, "m.py", "    return 1\n", long_line + "    return value\n")
    assert result.ok, result.output
    assert "1 new lint problem on the lines you wrote (project rules), fix them:" in result.output
    assert "m.py:6: [ruff E501] Line too long" in result.output             # the line the model wrote
    assert "F401" not in result.output and "m.py:2:" not in result.output   # legacy unused import and long line: silent
    assert diagnostics.CLEAN in result.output                       # the critical pass is still there


@needs_ruff
def test_without_a_project_configuration_the_result_is_the_critical_pass(services, tmp_path):
    source = "import os\n\n\ndef f():\n    return 1\n"
    project = project_with(tmp_path, "plain", {"m.py": source})
    context = make_context(services, project)
    with_default = edit(context, "m.py", "return 1", "return 2").output
    assert "project rules" not in with_default and "Formatted" not in with_default
    assert with_default.rstrip().endswith(diagnostics.CLEAN)
    # the same edit with the critical mode: byte-identical
    services.settings.agent.edit_lint = "critical"
    services.settings.agent.format_on_edit = False
    (project / "m.py").write_text(source, encoding="utf-8")
    assert edit(context, "m.py", "return 1", "return 2").output == with_default


@needs_ruff
def test_critical_mode_ignores_the_project_configuration(services, tmp_path):
    services.settings.agent.edit_lint = "critical"
    services.settings.agent.format_on_edit = False
    project = project_with(tmp_path, "crit", {"ruff.toml": RUFF_RULES, "m.py": LEGACY})
    context = make_context(services, project)
    result = edit(context, "m.py", "    return 1\n", "    value = '" + "y" * 70 + "'\n    return value\n")
    assert result.ok and "project rules" not in result.output and "E501" not in result.output
    assert result.output.rstrip().endswith(diagnostics.CLEAN)


@needs_ruff
def test_a_new_file_written_with_write_file_is_checked_whole(services, tmp_path):
    services.settings.agent.format_on_edit = False
    project = project_with(tmp_path, "newfile", {"ruff.toml": RUFF_RULES})
    context = make_context(services, project)
    result = run(WriteFileTool(), {"path": "fresh.py", "content": "import os\nimport sys\n\nprint(sys.argv)\n"}, context)
    assert result.ok and "File created" in result.output
    assert "1 new lint problem on the lines you wrote (project rules)" in result.output
    assert "fresh.py:1: [ruff F401]" in result.output


@needs_ruff
def test_apply_patch_reports_the_project_rules_too(services, tmp_path):
    from engine.tools.files.patch import ApplyPatchTool

    services.settings.agent.format_on_edit = False
    project = project_with(tmp_path, "patched", {"ruff.toml": RUFF_RULES, "m.py": LEGACY})
    context = make_context(services, project)
    assert run(ReadFileTool(), {"path": "m.py"}, context).ok
    patch = "--- a/m.py\n+++ b/m.py\n@@ -5,2 +5,3 @@\n def f():\n-    return 1\n+    value = '" + "y" * 70 + "'\n+    return value\n"
    result = run(ApplyPatchTool(), {"patch": patch}, context)
    assert result.ok, result.output
    assert "1 new lint problem on the lines you wrote (project rules)" in result.output
    assert "m.py:6: [ruff E501]" in result.output and "F401" not in result.output


@posix_only
def test_eslint_configuration_runs_the_project_eslint_on_the_changed_lines(services, tmp_path):
    services.settings.agent.format_on_edit = False
    project = project_with(tmp_path, "web", {".eslintrc.json": "{}", "app.js": "var x = 1;\nvar y = 2;\n"})
    (project / "node_modules" / ".bin").mkdir(parents=True)
    fake = project / "node_modules" / ".bin" / "eslint"
    report = ('[{"filePath":"app.js","messages":[{"ruleId":"no-unused-vars","line":1,"message":"x is unused"},'
              '{"ruleId":"semi","line":2,"message":"Missing semicolon"}]}]')
    fake.write_text(f"#!/bin/sh\ncat >/dev/null\nprintf '%s' '{report}'\n", encoding="utf-8")
    fake.chmod(0o755)
    context = make_context(services, project)
    result = edit(context, "app.js", "var y = 2;", "var y = 3")
    assert result.ok, result.output
    assert "1 new lint problem on the lines you wrote (project rules)" in result.output
    assert "app.js:2: [eslint semi] Missing semicolon" in result.output
    assert "no-unused-vars" not in result.output                            # line 1 was not written in this turn


@needs_ruff
def test_edit_time_lint_runs_go_to_the_verification_evidence(services, tmp_path):
    from engine.coding.verification import VerificationSession
    from engine.coding.verification.loop_hooks import register

    services.settings.agent.format_on_edit = False
    project = project_with(tmp_path, "evidence", {"ruff.toml": RUFF_RULES, "m.py": LEGACY})
    context = make_context(services, project)
    session = VerificationSession(project, level="standard", python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work")
    register(services, context.conversation_id, session)
    services.checkpoints.begin(context.conversation_id, "test turn")       # the turn's restore point: turn originals
    try:
        first = edit(context, "m.py", "    return 1\n", "    a = '" + "y" * 70 + "'\n    return a\n")
        assert "1 new lint problem" in first.output
        second = edit(context, "m.py", "    return a\n", "    b = '" + "z" * 75 + "'\n    return a + b\n")
        # both long lines are the turn's: listed again, counted once
        assert "2 new lint problems" in second.output
        runs = session.evidence.runs("lint")
        assert [r.source for r in runs] == ["edit", "edit"] and all(r.ok for r in runs)
        assert [r.counts["problems"] for r in runs] == [1, 2]
        assert [r.counts["new_warnings_on_changed_lines"] for r in runs] == [1, 1]
        assert session.evidence.summary()["new_warnings_on_changed_lines"] == 2
    finally:
        register(services, context.conversation_id, None)


# --------------------------------------------------------------------------- #
# Formatter on the turn's hunks, right after the write
# --------------------------------------------------------------------------- #

@needs_ruff
@posix_only
def test_formatter_runs_on_the_turn_hunks_right_after_the_write(services, tmp_path):
    services.settings.agent.coding_compact_results = False  # the diff is what this test reads
    project = project_with(tmp_path, "fmt", {"ruff.toml": 'line-length = 100\n\n[format]\nquote-style = "double"\n',
                                             "m.py": "legacy   =   'a'\n\n\ndef f():\n    return 1\n"})
    (project / ".venv" / "bin").mkdir(parents=True)
    os.symlink(RUFF, project / ".venv" / "bin" / "ruff")
    context = make_context(services, project)
    result = edit(context, "m.py", "    return 1", "    value   =   'b'\n    return value")
    assert result.ok, result.output
    # only the turn's lines were formatted: the legacy line keeps its spacing and quotes
    assert (project / "m.py").read_text() == "legacy   =   'a'\n\n\ndef f():\n    value = \"b\"\n    return value\n"
    assert '+    value = "b"' in result.display_output and "value   =   'b'" not in result.output
    assert "Formatted with ruff (project style): 1 line of this turn's edits changed" in result.output
    # the next edit works on the formatted text without re-reading
    again = run(EditFileTool(), {"path": "m.py", "old_text": '    value = "b"', "new_text": '    value = "c"'}, context)
    assert again.ok, again.output

    services.settings.agent.format_on_edit = False
    (project / "m.py").write_text("def g():\n    return 1\n", encoding="utf-8")
    off = edit(context, "m.py", "    return 1", "    value   =   'b'\n    return value")
    assert off.ok and "value   =   'b'" in (project / "m.py").read_text() and "Formatted" not in off.output


# --------------------------------------------------------------------------- #
# Detection, note, settings
# --------------------------------------------------------------------------- #

def test_ruff_configuration_detection_and_cached_project_tools(tmp_path):
    root = project_with(tmp_path, "detect", {"pyproject.toml": "[tool.ruff]\nline-length = 90\n"})
    assert ruff_configured(root)
    assert not ruff_configured(project_with(tmp_path, "none", {"pyproject.toml": "[project]\nname = 'x'\n"}))
    first = project_tools(root, sys.executable)
    assert project_tools(root, sys.executable) is first                      # the detection is cached...
    later = os.stat(root / "pyproject.toml").st_mtime + 5
    os.utime(root / "pyproject.toml", (later, later))
    assert project_tools(root, sys.executable) is not first                  # ... until a configuration file changes


def test_lint_note_lists_at_most_six_problems():
    problems = [Problem("ruff", "m.py", n, "E501", f"Line too long ({n + 100} > 60)", "warning") for n in range(1, 10)]
    note = lint_note(problems)
    assert note.startswith("9 new lint problems on the lines you wrote (project rules), fix them:")
    assert note.count("[ruff E501]") == NOTE_PROBLEMS and "... and 3 more" in note
    assert lint_note([]) == ""
    assert lint_note(problems[:1]).startswith("1 new lint problem on the lines")


def test_settings_defaults_in_the_code_and_in_the_configuration():
    from engine.core.settings.agent import AgentSettings

    defaults = AgentSettings()
    assert (defaults.edit_lint, defaults.format_on_edit, defaults.type_checks) == ("project", True, "standard")
    agent = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))["agent"]
    assert (agent["edit_lint"], agent["format_on_edit"], agent["type_checks"]) == ("project", True, "standard")
