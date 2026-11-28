"""Serious lint as a mandatory selection criterion: only NEW serious findings (by identity) exclude an attempt."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.analysis import serious_lint
from engine.coding.analysis.diagnostics import ruff_executable
from engine.coding.strategies.arena import AttemptResult, eligibility_problem

needs_ruff = pytest.mark.skipif(ruff_executable() is None, reason="ruff not installed")

BASE = "import os\n\n\ndef f():\n    return os.sep\n"
BASE_WITH_F821 = "def f():\n    return missing_name\n"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _fresh_cache():
    serious_lint.forget_cache()
    yield
    serious_lint.forget_cache()


def _attempt_after(tmp_path: Path, before: str | None, after: str, name: str = "a.py") -> AttemptResult:
    """An attempt changing `name` from `before` to `after`, scored by the arena's lint step on a fake worktree."""
    from engine.agents.specialists.arena_runner.scoring import lint_changes

    (tmp_path / name).write_text(after, encoding="utf-8")
    attempt = AttemptResult(1, status="done", changes=[{"path": name, "before": before, "after": after}],
                            files=[{"path": name, "status": "modified" if before is not None else "added"}])
    run(lint_changes(SimpleNamespace(path=tmp_path), attempt))
    return attempt


def test_code_list_is_the_owners():
    for code in ("F821", "F822", "F823", "F811", "F632", "F701", "F706", "F722", "E902", "E999", "invalid-syntax",
                 "no-undef", "no-unreachable", "no-dupe-keys", "no-redeclare", "constructor-super", "no-const-assign",
                 "getter-return", "parse"):
        assert serious_lint.is_serious(code), code
    for code in ("E501", "F401", "F841", "W291", "F631", "F824", "no-unused-vars", "semi", "quotes"):
        assert not serious_lint.is_serious(code), code


@needs_ruff
def test_new_undefined_name_excludes(tmp_path):
    attempt = _attempt_after(tmp_path, BASE, BASE + "\n\ndef g():\n    return undefined_thing\n")
    assert attempt.serious_lint_before == [] and len(attempt.serious_lint) == 1
    reason = eligibility_problem(attempt, None, tests_available=False)
    assert reason.startswith("1 serious lint errors introduced: F821")
    assert "undefined_thing" in reason and "a.py" in reason


@needs_ruff
def test_pre_existing_undefined_name_is_kept_even_when_its_line_moves(tmp_path):
    after = "# a comment\n# another\n" + BASE_WITH_F821 + "\n\ndef g():\n    return 1\n"
    attempt = _attempt_after(tmp_path, BASE_WITH_F821, after)
    assert attempt.serious_lint == attempt.serious_lint_before != []
    assert eligibility_problem(attempt, None, tests_available=False) == ""


@needs_ruff
def test_a_second_copy_of_a_pre_existing_finding_is_introduced(tmp_path):
    attempt = _attempt_after(tmp_path, BASE_WITH_F821, BASE_WITH_F821 + "\n\ndef g():\n    return missing_name\n")
    assert eligibility_problem(attempt, None, tests_available=False).startswith("1 serious lint errors introduced")


@needs_ruff
def test_f811_message_ignores_the_line_it_names(tmp_path):
    before = "import os\nimport os\n"
    attempt = _attempt_after(tmp_path, before, "\n\n" + before)
    assert attempt.serious_lint and attempt.serious_lint == attempt.serious_lint_before


@needs_ruff
def test_new_syntax_error_in_a_new_file_excludes(tmp_path):
    attempt = _attempt_after(tmp_path, None, "def f(:\n    pass\n", name="new.py")
    assert "invalid-syntax" in eligibility_problem(attempt, None, tests_available=False)


def test_new_style_finding_does_not_exclude():
    style = ["a.py:1:89: E501 Line too long (120 > 88)", "a.py:2:1: F401 [*] `os` imported but unused"]
    scan = serious_lint.serious_from_diagnostics("a.py", style)
    assert scan.checked and scan.findings == []
    attempt = AttemptResult(1, status="done", changes=[{}], lint_errors=2, serious_lint=[], serious_lint_before=[])
    assert eligibility_problem(attempt, None, tests_available=False) == ""


def test_lint_not_run_means_no_exclusion(tmp_path):
    attempt = _attempt_after(tmp_path, "# notes\n", "# notes\nundefined\n", name="README.md")
    assert attempt.serious_lint is None and attempt.serious_lint_before is None
    assert eligibility_problem(attempt, None, tests_available=False) == ""
    from engine.agents.specialists.arena_runner.running import describe_attempt
    assert serious_lint.NOT_COMPARED in describe_attempt(attempt, 0)
    assert serious_lint.lint_problem(None, [["a.py", "F821", "Undefined name `x`"]]) == ""


def test_timed_out_checker_is_not_compared():
    scan = serious_lint.serious_from_diagnostics("a.py", ["a.py: not checked (the checker timed out after 30 s)"])
    assert not scan.checked


def test_reason_is_capped():
    new = [("a.py", "F821", f"Undefined name `n{i}`") for i in range(9)]
    reason = serious_lint.introduced_reason(new)
    assert reason.startswith("9 serious lint errors introduced: F821 Undefined name `n0` in a.py")
    assert "(+4 more)" in reason and len(reason) <= serious_lint.MAX_REASON_CHARS


def test_node_check_parse_error_is_serious():
    lines = ["/tmp/x/c.js:2", "", "SyntaxError: Unexpected end of input", "    at wrapSafe (node:internal)"]
    scan = serious_lint.serious_from_diagnostics("c.js", lines)
    assert scan.findings == [("c.js", "parse", "SyntaxError: Unexpected end of input")]


def _eslint_output(*rules: str) -> str:
    return json.dumps([{"messages": [{"ruleId": rule, "message": f"'{rule}x' problem", "line": 3 + i}
                                      for i, rule in enumerate(rules)]}])


def test_eslint_no_undef_excludes_and_style_does_not(tmp_path, monkeypatch):
    from engine.coding.analysis import edit_lint

    outputs = {"before": _eslint_output("semi"), "after": _eslint_output("semi", "no-undef", "quotes")}

    async def fake_run(argv, text, cwd, timeout_s):
        return outputs["after" if "AFTER" in text else "before"]

    monkeypatch.setattr(edit_lint, "project_tools", lambda root, python, local: edit_lint.ProjectTools(eslint=("eslint",)))
    monkeypatch.setattr(edit_lint, "_run_stdin", fake_run)
    base, scan = run(serious_lint.compare_change("src/app.ts", "const a = 1\n", serious_lint.FileScan(False),
                                                 tmp_path, "const a = 1 // AFTER\n"))
    assert base.checked and scan.checked
    new = serious_lint.introduced(base.findings, scan.findings)
    assert [code for _, code, _ in new] == ["no-undef"]
    assert serious_lint.introduced_reason(new).startswith("1 serious lint errors introduced: no-undef")


def test_eslint_not_configured_is_not_checked(tmp_path):
    scan = run(serious_lint.eslint_scan(tmp_path, "src/app.ts", "x\n"))
    assert not scan.checked


@needs_ruff
def test_agentless_static_problems_uses_identity(tmp_path):
    from engine.coding.analysis.diagnostics import diagnose_file
    from engine.coding.strategies.agentless_checks import static_problems

    (tmp_path / "a.py").write_text(BASE_WITH_F821, encoding="utf-8")
    original = {"a.py": run(diagnose_file(tmp_path / "a.py", limit=None))}
    kept = run(static_problems({"a.py": "# moved\n" + BASE_WITH_F821}, original))
    assert kept == ("", 0)
    problem, _ = run(static_problems({"a.py": BASE_WITH_F821 + "y = other_missing\n"}, original))
    assert problem.startswith("1 serious lint errors introduced: F821")


@needs_ruff
def test_try_candidates_marks_an_attempt_that_adds_a_serious_finding(tmp_path):
    from engine.coding.analysis.diagnostics import diagnose_file
    from engine.tools.code.candidates import TryCandidatesTool

    path = tmp_path / "m.py"
    path.write_text(BASE + "x = nope\n", encoding="utf-8")
    context = SimpleNamespace(project_root=tmp_path, services=SimpleNamespace(settings=None))
    problems = run(diagnose_file(path, limit=None))
    new = run(TryCandidatesTool._serious_lint_introduced(context, path, BASE, BASE + "x = nope\n", problems))
    assert [code for _, code, _ in new] == ["F821"]
    assert run(TryCandidatesTool._serious_lint_introduced(context, path, BASE + "x = nope\n", BASE + "x = nope\n",
                                                          problems)) == []


def test_eslint_checks_the_same_content_once(tmp_path, monkeypatch):
    """The baseline of every attempt is the same file: eslint runs on it once (the owner, 2026-10-29)."""
    from engine.coding.analysis import edit_lint

    calls = []

    async def fake_run(argv, text, cwd, timeout_s):
        calls.append(text)
        return _eslint_output("no-undef")

    monkeypatch.setattr(edit_lint, "project_tools", lambda root, python, local: edit_lint.ProjectTools(eslint=("eslint",)))
    monkeypatch.setattr(edit_lint, "_run_stdin", fake_run)
    first = run(serious_lint.eslint_scan(tmp_path, "src/app.ts", "const a = b\n"))
    again = run(serious_lint.eslint_scan(tmp_path, "src/app.ts", "const a = b\n"))
    other = run(serious_lint.eslint_scan(tmp_path, "src/app.ts", "const a = c\n"))
    assert first.checked and again.findings == first.findings and other.checked
    assert calls == ["const a = b\n", "const a = c\n"]
