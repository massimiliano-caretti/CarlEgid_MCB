"""The verdict of a check and its findings and note for the model."""

from __future__ import annotations

from typing import Callable


from engine.coding.verification.static_parsers import (  # noqa: F401  (re-exported: import them from here)
    CARGO_SHORT, ERROR, GCC_STYLE, GO_COMPILE_ERROR, LINE_COLUMN, MYPY_LINE, RUFF_ERROR_CODES, TSC_LINE, WARNING, Problem,
    _relative_to, parse_bash_n, parse_cargo_check, parse_eslint, parse_go_vet, parse_gofmt, parse_mypy, parse_node_check,
    parse_pyflakes, parse_ruff, parse_shellcheck, parse_tsc)

from engine.coding.verification.static_checks.common import (
    MAX_PROBLEMS,
    NOTE_MAX_ERRORS,
    NOTE_MAX_WARNINGS,
    PROJECT_CONFIG_LINTERS,
    WARNINGS_ARE_PROJECT_RULES,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.static_checks.common import StaticOutcome


def _verdict(code: int, output: str, timeout: float, parse: Callable[[], list[Problem]]) -> tuple[list[Problem] | None, str]:
    """
    (problems, "") of a finished run, or (None, why) when it gave no verdict: timed out, could not start, or failed
    (non-zero exit) with nothing readable in its output (a crash, a broken configuration, a missing module).
    """
    if code == -1 and "Timed out" in output:
        return None, f"did not finish in {timeout:.0f} s"
    problems = parse()
    if problems or code == 0:
        return problems, ""
    tail = " ".join((output or "").strip().splitlines()[-1:])[:160]
    return None, f"exit code {code} with no readable result" + (f" ({tail})" if tail else "")


def outcome_findings(outcome: StaticOutcome) -> list:
    """static_error / static_warning findings (one per tool and severity) of the new problems."""
    from engine.coding.verification import findings as F

    result = []
    tools = []
    for problem in outcome.new:
        if problem.tool not in tools:
            tools.append(problem.tool)
    for tool in tools:
        errors = [p for p in outcome.new if p.tool == tool and p.severity == ERROR]
        warnings = [p for p in outcome.new if p.tool == tool and p.severity != ERROR]
        if errors:
            result.append(F.static_error(tool, [p.text() for p in errors[:MAX_PROBLEMS]], [p.file for p in errors]))
        if warnings:
            result.append(F.static_warning(tool, [p.text() for p in warnings[:MAX_PROBLEMS]], [p.file for p in warnings]))
    return result


def note_for_model(outcome: StaticOutcome) -> str:
    """Note after a batch of edits ("" when nothing new); warnings of a config-aware linter are the project's own rules."""
    lines = [f"[Automatic static checks after your edits] {len(outcome.errors)} new error(s), "
             f"{len(outcome.warnings)} new warning(s) in the files you changed (pre-existing problems are not listed):"]
    lines += [f"- {p.text()}" for p in outcome.errors[:NOTE_MAX_ERRORS]]
    lines += [f"- {p.text()}" for p in outcome.warnings[:NOTE_MAX_WARNINGS]]
    closing = "Fix the errors before going on." if outcome.errors else ""
    if outcome.warnings and any(tool in PROJECT_CONFIG_LINTERS for tool in outcome.checked):
        closing = ("Fix the errors; the " if outcome.errors else "The ") + WARNINGS_ARE_PROJECT_RULES
    return "\n".join(lines + ([closing] if closing else [])) if outcome.new else ""
