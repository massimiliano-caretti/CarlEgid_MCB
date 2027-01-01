"""
Type checkers of the batch-end static checks (static_checks.StaticChecker.project_tools): mypy and pyright on the
changed Python files when the PROJECT configures them (mypy.ini / .mypy.ini / [tool.mypy] / [mypy] of setup.cfg;
pyrightconfig.json / [tool.pyright]), from the verification level agent.type_checks: standard (default) | thorough
(as before: thorough only) | off. New problems only, like every static check; the errors block the turn because the
configuration is the project's own contract. Programs, never installed: mypy / pyright next to the agent's Python
interpreter, pyright of the project's node_modules (only when the project's programs are trusted:
engine/coding/workspace/project_trust.py), then the PATH and CarlEgid's extra program folders through the language packs'
resolver (engine/coding/language_packs/toolchains.find_program).
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.coding.verification.static_checks import (ERROR, STANDARD, THOROUGH, WARNING, Problem, _ProjectTool,
                                                      _relative_to, _sibling_or_path, mypy_configured, node_bin, parse_mypy)

OFF = "off"
LEVEL_RANK = {STANDARD: 1, THOROUGH: 2}
MYPY_ARGUMENTS = ("--no-error-summary", "--show-error-codes", "--no-color-output", "--follow-imports=silent")
PYRIGHT_ARGUMENTS = ("--outputjson",)


def pyright_configured(root: Path) -> bool:
    """The project configures pyright: pyrightconfig.json or a [tool.pyright] table in pyproject.toml."""
    if (root / "pyrightconfig.json").is_file():
        return True
    try:
        return "[tool.pyright" in (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def parse_pyright(output: str, cwd: Path, root: Path) -> list[Problem]:
    """pyright --outputjson: generalDiagnostics with a 0-based start line; information-level hints are not problems."""
    start = output.find("{")
    try:
        data = json.loads(output[start:]) if start >= 0 else {}
    except ValueError:
        return []
    problems = []
    for item in (data.get("generalDiagnostics") or []) if isinstance(data, dict) else []:
        severity = str(item.get("severity") or "")
        if severity not in ("error", "warning"):
            continue
        line = int(((item.get("range") or {}).get("start") or {}).get("line") or 0) + 1
        message = str(item.get("message") or "").strip().splitlines()
        problems.append(Problem("pyright", _relative_to(str(item.get("file") or ""), cwd), line, str(item.get("rule") or ""),
                                message[0] if message else "", ERROR if severity == "error" else WARNING))
    return problems


def due(checker) -> bool:
    """The type checkers run at the checker's level (agent.type_checks is the lowest level that runs them)."""
    wanted = str(getattr(checker, "type_checks", STANDARD) or STANDARD).strip().lower()
    return wanted != OFF and LEVEL_RANK.get(checker.level, 0) >= LEVEL_RANK.get(wanted, 99)


def program(checker, name: str) -> str:
    """The checker's program for this project ("" = not installed): the agent's environment, the trusted project, the PATH."""
    from engine.coding.language_packs.toolchains import find_program
    from engine.coding.workspace.project_trust import is_project_local

    allowed = checker.local_tools_allowed()
    inside = node_bin(checker.root, name)                           # pyright shipped in the project's node_modules
    if inside and not allowed:
        checker.untrusted.add(name)
    for found in (_sibling_or_path(name, checker.python), inside if allowed else None,
                  find_program(name, checker.root, local=allowed)):
        if found and (allowed or not is_project_local(found, checker.root)):
            return found
    return ""


def type_check_tools(checker, py_files: list[str]) -> list[tuple[_ProjectTool, list[str]]]:
    """(tool, files) of the configured type checkers when they are due at this level; never installs anything."""
    if not py_files or not due(checker):
        return []
    tools: list[tuple[_ProjectTool, list[str]]] = []
    if mypy_configured(checker.root):
        mypy = program(checker, "mypy")
        if mypy:
            tools.append((_ProjectTool("mypy", [mypy, *MYPY_ARGUMENTS, *py_files], parse_mypy), py_files))
        elif "mypy" not in checker.untrusted:
            checker.missing.add("mypy")                             # configured, not installed: not run
    if pyright_configured(checker.root):
        pyright = program(checker, "pyright")
        if pyright:
            tools.append((_ProjectTool("pyright", [pyright, *PYRIGHT_ARGUMENTS, *py_files], parse_pyright), py_files))
        elif "pyright" not in checker.untrusted:
            checker.missing.add("pyright")
    return tools


__all__ = ["due", "parse_pyright", "program", "pyright_configured", "type_check_tools"]
