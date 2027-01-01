"""
Quick diagnostics of code files, run right after every edit.

The model receives the errors in the same step in which it edited the file and
fixes them before going on (instead of discovering them only by running the program).
Only certain problems are reported, not style issues:
  Python      ruff with the "critical" rules (syntax, undefined names, wrong comparisons)
              (without ruff: compilation with py_compile)
  JavaScript  node --check
  JSON/YAML/TOML  loading with the parser
  Shell       bash -n
  Godot       scripts by Godot itself, scenes, resources and project.godot by their structure (godot_files.py)
A file of another type is not checked here, and the answer says so (report): "no errors" on a file nobody looked at was
believed (a script with five errors).
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import sys
import tomllib
from pathlib import Path

import yaml

from engine.core.platform import spawn

DIAGNOSTIC_TIMEOUT_S = 30
MAX_DIAGNOSTIC_LINES = 15
# ruff rules that indicate real errors (the same "critical" set used by flake8 in serious projects)
RUFF_CRITICAL_RULES = "E9,F63,F7,F82,F811"


def ruff_executable() -> str | None:
    candidates = [Path(sys.executable).parent / "ruff", Path.home() / "miniforge3" / "bin" / "ruff"]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return shutil.which("ruff")


class DiagnosticsTimeout(Exception):
    """The checker did not finish: the file was NOT checked (never reported as "no errors")."""


async def _run(arguments: list[str], cwd: Path) -> tuple[int, str]:
    try:
        process = await spawn.start(                    # off the loop (PERF1)
            *arguments, cwd=str(cwd), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError as exc:
        return 0, f"(diagnostics not available: {type(exc).__name__})"
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=DIAGNOSTIC_TIMEOUT_S)
    except asyncio.TimeoutError:
        await kill_and_reap(process)
        raise DiagnosticsTimeout() from None
    except asyncio.CancelledError:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
        raise
    return process.returncode or 0, output.decode(errors="replace")


async def kill_and_reap(process: asyncio.subprocess.Process, wait_s: float = 5.0) -> None:
    """Kills a child process that ran over its time and waits for it (no orphan, no zombie)."""
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(asyncio.shield(process.wait()), timeout=wait_s)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        pass


async def python_diagnostics(path: Path) -> list[str]:
    ruff = ruff_executable()
    if ruff:
        code, output = await _run([ruff, "check", "--no-cache", "--isolated", "--select", RUFF_CRITICAL_RULES,
                                   "--output-format", "concise", str(path)], path.parent)
        lines = [line for line in output.splitlines() if ":" in line and not line.startswith(("Found", "All checks"))]
        return lines if code else []
    code, output = await _run([sys.executable, "-m", "py_compile", str(path)], path.parent)
    return output.strip().splitlines()[-4:] if code else []


def _config_problems(path: Path) -> list[str]:
    """JSON / YAML / TOML errors by the edit guard's own parsers: the file's own encoding (UTF-16, latin-1 kept by the
    edit tools), a multi-document YAML stream and custom tags (!Ref) are valid, as check_syntax says after an edit."""
    from engine.core.atomic_write import decode_text
    from engine.coding.workspace.edit_guard import check_syntax

    found = check_syntax(path, decode_text(path.read_bytes())[0])
    return [f"{path.name}:{issue.line}:{issue.column}: {issue.message}" for issue in (found.issues if found else [])]


async def diagnose_file(path: Path, limit: int | None = MAX_DIAGNOSTIC_LINES) -> list[str]:
    """Errors found in the file (empty list = no problem or file type not checked); limit None = all of them
    (serious_lint compares the full lists of a baseline and an attempt)."""
    suffix = path.suffix.lower()
    try:
        if suffix == ".py":
            problems = await python_diagnostics(path)
        elif suffix in (".js", ".mjs", ".cjs") and shutil.which("node"):
            code, output = await _run(["node", "--check", str(path)], path.parent)
            problems = output.strip().splitlines()[:6] if code else []
        elif suffix in (".json", ".yaml", ".yml", ".toml"):
            problems = _config_problems(path)
        elif suffix in (".sh", ".bash"):
            code, output = await _run(["bash", "-n", str(path)], path.parent)
            problems = output.strip().splitlines() if code else []
        elif suffix == ".gd":
            from engine.coding.analysis import godot_files
            found = await godot_files.script_problems(path, _run) if godot_files.available() else []
            problems = [f"{path.name}: {NOT_CHECKED} (Godot gave no answer)"] if found is None else found
        elif suffix in (".tscn", ".tres"):
            from engine.coding.analysis import godot_files
            problems = godot_files.scene_problems(path, path.read_text(encoding="utf-8", errors="replace"))
        elif path.name == "project.godot":
            from engine.coding.analysis import godot_files
            problems = godot_files.project_problems(path, path.read_text(encoding="utf-8", errors="replace"))
        else:
            problems = []
    except (ValueError, yaml.YAMLError, tomllib.TOMLDecodeError) as exc:
        problems = [f"{path.name}: {exc}"]
    except DiagnosticsTimeout:
        problems = [f"{path.name}: {NOT_CHECKED} (the checker timed out after {DIAGNOSTIC_TIMEOUT_S} s)"]
    return problems if limit is None else problems[:limit]


NOT_CHECKED = "not checked"
# A clean result names what was checked: the model must not read it as "lint clean" (the project's own lint rules run
# in the static checks at the end of the batch of edits, engine/coding/verification/static_checks/)
CLEAN = "Syntax / undefined-name check: no errors (the project's lint rules run at the end of the batch)."


CHECKED = (".py", ".json", ".yaml", ".yml", ".toml", ".sh", ".bash", ".tscn", ".tres", ".godot")
PROSE = (".md", ".txt", ".rst", ".csv", ".tsv", ".log", ".svg", ".xml", ".html", ".htm", ".ini", ".cfg", "")
SYNTAX_ONLY = "Syntax check: no errors. Names and types are not checked here: build or run it before saying it works."
NO_CHECKER = "Not checked: there is no checker here for {suffix} files. Build or run it before saying it works."


def _program_for(suffix: str) -> bool:
    """The program that checks this type is on the computer."""
    if suffix in (".js", ".mjs", ".cjs"):
        return bool(shutil.which("node"))
    if suffix == ".gd":
        from engine.coding.analysis import godot_files
        return bool(godot_files.available())
    return False


def report(path: Path, problems: list[str], text: str) -> str:
    """What the write's result says of the check: format_diagnostics, and never "no errors" for a file nobody read."""
    suffix = path.suffix.lower()
    if problems or suffix in CHECKED or suffix in PROSE or _program_for(suffix):
        return format_diagnostics(problems)
    from engine.coding.workspace import edit_guard

    if suffix in edit_guard.TREE_SITTER_LANGUAGES:     # parsed by the edit guard before the write
        found = edit_guard.check_syntax(path, text)
        if found is not None and not found.issues:
            return SYNTAX_ONLY
    return NO_CHECKER.format(suffix=suffix)


def nothing_found(path: Path) -> str:
    """The end of a "Diagnostics of X" line without problems: "no problems." only for a type that was checked."""
    try:
        said = report(path, [], path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return "no problems."
    return "no problems." if said == CLEAN else said


def format_diagnostics(problems: list[str]) -> str:
    if not problems:
        return CLEAN
    if len(problems) == 1 and f": {NOT_CHECKED} (" in problems[0]:
        return f"Diagnostics: not run ({problems[0]})."
    listing = "\n".join(f"  {line}" for line in problems)
    return f"WARNING, the diagnostics found errors: fix them before continuing.\n{listing}"
