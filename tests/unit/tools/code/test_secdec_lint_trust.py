"""
Lint / build tools shipped INSIDE a project (node_modules/.bin, vendor/bin, bin/) run only in a project the user
trusts, as the language servers already do: lang_check asks once per cloned / downloaded project (remembered) and
falls back to the program installed on the computer; the coding verification leaves the project's eslint / tsc out.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.workspace import project_trust
from engine.coding.language_packs import toolchains


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    folder = root / "node_modules" / ".bin"
    folder.mkdir(parents=True)
    eslint = folder / "eslint"
    eslint.write_text("#!/bin/sh\n")
    eslint.chmod(0o755)
    (root / "eslint.config.js").write_text("export default [];\n")
    (root / "package.json").write_text('{"name": "x"}')
    (root / "app.js").write_text("const a = 1;\n")
    return root


def test_find_program_without_local_programs(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: None)
    assert toolchains.find_program("local:eslint", root).endswith(os.path.join("node_modules", ".bin", "eslint"))
    assert toolchains.find_program("local:eslint", root, local=False) == ""
    # a PATH entry pointing into the project is the project's program too
    inside = str(root / "node_modules" / ".bin" / "eslint")
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: inside)
    assert toolchains.find_program("eslint", root, local=False) == ""
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: "/usr/bin/eslint")
    assert toolchains.find_program("local:eslint|eslint", root, local=False) == "/usr/bin/eslint"


def _context(tmp_path, root, answers, permissions_answer=False):
    async def request(conversation_id, tool, arguments, summary, emit, **kwargs):
        answers.append((tool, arguments))
        return permissions_answer

    async def status(text):
        return None

    settings = SimpleNamespace(agent=SimpleNamespace(project_local_tools="ask_downloaded", max_tool_output_chars=10000),
                               paths=SimpleNamespace(data_dir=str(tmp_path / "data")),
                               langpacks=SimpleNamespace(timeout_s=30))
    return SimpleNamespace(services=SimpleNamespace(settings=settings, permissions=SimpleNamespace(request=request)),
                           conversation_id="c1", emit=None, restricted=False, computer_access=True,
                           workspace=tmp_path, project_root=root, code_root=root, status=status)


@pytest.fixture()
def foreign(monkeypatch):
    project_trust.reset_cache()
    monkeypatch.setattr(project_trust, "foreign_reason", lambda root: "cloned repository (first commit by x@y)")
    yield
    project_trust.reset_cache()


def _patch_run(monkeypatch, seen):
    from engine.security.guards import deletion_runtime
    from engine.sandbox import core as sandbox

    async def fake_run(plan, argv, cwd, timeout_s, **kwargs):
        seen.append(list(argv))
        return SimpleNamespace(code=0, output="ok", note=lambda: "", deletion_note="")

    async def no_net(tool, arguments, context, plan, **kwargs):
        return None, None

    monkeypatch.setattr(sandbox.runner, "run_sandboxed", fake_run)
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda context, **kwargs: SimpleNamespace(isolated=False))
    monkeypatch.setattr(deletion_runtime, "open_net", no_net)


def test_lang_check_asks_once_and_falls_back_to_the_installed_program(tmp_path, monkeypatch, foreign):
    from engine.tools.code.language_packs import LangCheckTool

    root = _project(tmp_path)
    seen, answers = [], []
    _patch_run(monkeypatch, seen)
    monkeypatch.setattr(toolchains, "CHECKS", {"javascript": {"lint": (
        toolchains.Check("ESLint", "local:eslint|eslint", ("@files",), extensions=(".js",)),)}})
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: "/usr/bin/eslint" if name == "eslint" else None)
    context = _context(tmp_path, root, answers, permissions_answer=False)
    result = asyncio.run(LangCheckTool()._run_check({}, context, "javascript", "lint", root, ["app.js"]))
    assert answers and answers[0][0] == project_trust.PERMISSION_TOOL
    assert result.ok and seen and seen[-1][0] == "/usr/bin/eslint"          # the computer's eslint, not the project's
    # remembered: no second question, still not the project's copy
    asyncio.run(LangCheckTool()._run_check({}, context, "javascript", "lint", root, ["app.js"]))
    assert len(answers) == 1 and seen[-1][0] == "/usr/bin/eslint"


def test_lang_check_denied_without_installed_program_says_why(tmp_path, monkeypatch, foreign):
    from engine.tools.code.language_packs import LangCheckTool

    root = _project(tmp_path)
    seen, answers = [], []
    _patch_run(monkeypatch, seen)
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: None)
    context = _context(tmp_path, root, answers, permissions_answer=False)
    result = asyncio.run(LangCheckTool()._run_check({}, context, "javascript", "lint", root, ["app.js"]))
    assert not result.ok and "did not trust its programs" in result.output and not seen


def test_lang_check_trusted_project_uses_its_own_tool(tmp_path, monkeypatch, foreign):
    from engine.tools.code.language_packs import LangCheckTool

    root = _project(tmp_path)
    seen, answers = [], []
    _patch_run(monkeypatch, seen)
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: "/usr/bin/eslint")
    context = _context(tmp_path, root, answers, permissions_answer=True)
    result = asyncio.run(LangCheckTool()._run_check({}, context, "javascript", "lint", root, ["app.js"]))
    assert result.ok and len(answers) == 1 and seen[-1][0] == str(root / "node_modules" / ".bin" / "eslint")


def test_own_project_unchanged_no_question(tmp_path, monkeypatch):
    from engine.tools.code.language_packs import LangCheckTool

    project_trust.reset_cache()
    monkeypatch.setattr(project_trust, "foreign_reason", lambda root: "")
    root = _project(tmp_path)
    seen, answers = [], []
    _patch_run(monkeypatch, seen)
    context = _context(tmp_path, root, answers)
    asyncio.run(LangCheckTool()._run_check({}, context, "javascript", "lint", root, ["app.js"]))
    assert not answers and seen[-1][0] == str(root / "node_modules" / ".bin" / "eslint")
    project_trust.reset_cache()


def test_static_checker_leaves_untrusted_project_linters_out(tmp_path, monkeypatch):
    from engine.coding.verification.static_checks import STANDARD, StaticChecker

    root = _project(tmp_path)
    trusted = StaticChecker(root, level=STANDARD)
    assert "eslint" in [tool.name for tool in trusted.file_tools("app.js")]
    untrusted = StaticChecker(root, level=STANDARD, local_tools=lambda: False)
    assert "eslint" not in [tool.name for tool in untrusted.file_tools("app.js")]
    outcome = asyncio.run(untrusted.check(["app.js"], {"app.js": None}, allowance=lambda: 0.0))
    assert any("eslint" in reason and "not trusted" in reason for reason in outcome.skipped)
    failing = StaticChecker(root, level=STANDARD, local_tools=lambda: 1 / 0)          # an error = not allowed
    assert "eslint" not in [tool.name for tool in failing.file_tools("app.js")]
