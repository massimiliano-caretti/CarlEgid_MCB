"""
Project-rule lint and formatting right after every write (edit_file / multi_edit / replace_symbol / edit_notebook
through engine/tools/files/edit.py write_and_report, write_file, apply_patch): the model reads, in the same tool
result, what the PROJECT's own linter says about the lines it wrote, instead of meeting those problems only in the
batch-end static checks or in the final report.

  critical diagnostics  diagnostics.py as before (ruff --isolated with the critical rules, node --check...): byte for byte
  project lint          when the project configures a linter (ruff.toml / .ruff.toml / [tool.ruff] in pyproject.toml; an
                        eslint configuration, detected as the static checks do) it runs with the project's own
                        configuration on the new content (stdin, cwd = project root) and only the problems on the lines
                        CHANGED in this turn are kept (static_checks.changed_lines against the turn's original from the
                        restore point, else the text before this edit): legacy noise never shows. Codes the critical
                        diagnostics already report are not repeated. At most NOTE_PROBLEMS are listed.
  formatter             the project's formatter (auto_format.detect_formatters) runs on the file right after the write,
                        on the turn's hunks only (auto_format.format_turn -> apply_turn_hunks), also in lean turns: the
                        diff and the numbered lines of the tool result show the formatted code with its real line numbers,
                        so the model does not edit stale text at the next step.

  agent.edit_lint       project (default) | critical (the diagnostics alone: the result text exactly as before)
  agent.format_on_edit  true (default) | false (the formatter runs at the end of the turn only, full harness)
  language server       NEW errors of the editor (VS Code) or of an already running language server for the written
                        content (edit_lsp.py; agent.edit_lsp_diagnostics auto | warnings | off = the text as before)

Detection (configuration files, programs, formatters) is cached per project root, trust and configuration signature
(mtimes of the configuration files and tool folders): a turn pays it once. Programs inside a project that looks cloned
or downloaded run only once the user allowed them (engine/coding/workspace/project_trust.py; never asked here, the PATH
ones are used otherwise). Time caps per edit: LINT_TIMEOUT_S for the linter, auto_format's for the formatter. Every
edit-time lint run goes to the verification evidence (RunRecord kind "lint", source "edit", counts
new_warnings_on_changed_lines = problems not reported earlier in the turn) when the turn has a verification session.
Tool-result text only: prompts are untouched. Never raises into the tool.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from engine.core.platform import spawn
from engine.coding.analysis.diagnostics import diagnose_file, format_diagnostics, kill_and_reap
from engine.coding.analysis.edit_lsp import lsp_note, reported_lines
from engine.core.atomic_write import decode_text, read_text_file
from engine.core.service_views import PermissionsSandbox

if TYPE_CHECKING:
    from engine.coding.verification.static_checks import Problem

# The verification package is imported inside the functions: the edit tools import this module at start-up
logger = logging.getLogger(__name__)

MODE_PROJECT, MODE_CRITICAL = "project", "critical"
LINT_TIMEOUT_S = 10.0
NOTE_PROBLEMS = 6                    # problems listed in the tool result (the rest is counted)
MAX_KEPT = 40
CACHE_TTL_S = 600.0                  # a program installed meanwhile is seen after this (or after a configuration change)
MAX_CACHED_ROOTS = 64
PYTHON_SUFFIXES = (".py", ".pyw", ".pyi")
ESLINT_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte")
RUFF_CONFIGS = ("ruff.toml", ".ruff.toml")
CRITICAL_RUFF_CODES = ("E9", "F63", "F7", "F82", "F811", "syntax")   # diagnostics.RUFF_CRITICAL_RULES: already reported
NO_COLOR_ENV = {"NO_COLOR": "1", "FORCE_COLOR": "0", "TERM": "dumb"}
RUFF_ARGUMENTS = ("check", "--no-cache", "--exit-zero", "--output-format", "json", "--stdin-filename")
ESLINT_ARGUMENTS = ("--format", "json", "--stdin", "--stdin-filename")


@dataclass
class ProjectTools:
    """The project's linters (argv prefixes, () = not configured or not installed) and formatters (suffix -> Formatter)."""
    ruff: tuple[str, ...] = ()
    eslint: tuple[str, ...] = ()
    formatters: dict = field(default_factory=dict)


@dataclass
class EditChecks:
    after: str                                   # the content now on disk (formatted when the formatter changed turn lines)
    text: str                                    # the diagnostics block of the tool result
    problems: list[Problem] = field(default_factory=list)      # project-rule problems on the changed lines
    formatted_lines: int = 0


# --------------------------------------------------------------------------- #
# Detection (cached)
# --------------------------------------------------------------------------- #

def ruff_configured(root: Path) -> bool:
    """The project configures ruff: ruff.toml / .ruff.toml or a [tool.ruff] table in pyproject.toml."""
    if any((root / name).is_file() for name in RUFF_CONFIGS):
        return True
    try:
        return "[tool.ruff" in (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _signature(root: Path) -> tuple:
    """mtimes of the configuration files and tool folders: the detection is redone when one of them changes."""
    from engine.coding.assist.auto_format import BIN_FOLDERS, PRETTIER_CODE_CONFIGS, PRETTIER_CONFIGS
    from engine.coding.verification.static_checks import ESLINT_CONFIGS

    names = (*RUFF_CONFIGS, "pyproject.toml", "package.json", "Cargo.toml", "rustfmt.toml", ".rustfmt.toml",
             *ESLINT_CONFIGS, *PRETTIER_CONFIGS, *PRETTIER_CODE_CONFIGS, *BIN_FOLDERS)
    marks = []
    for name in names:
        try:
            marks.append(os.stat(root / name).st_mtime_ns)
        except OSError:
            marks.append(None)
    return tuple(marks)


_cache: OrderedDict[tuple[str, bool], tuple[tuple, float, ProjectTools]] = OrderedDict()


def project_tools(root: Path, python: str = "", local: bool = True) -> ProjectTools:
    """
    The project's linters and formatters (never raises, never installs). local=False: no program from inside the
    project (an untrusted cloned / downloaded one). Cached per root, trust and configuration signature.
    """
    key = (str(root), bool(local))
    signature = _signature(root)
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and cached[0] == signature and now - cached[1] < CACHE_TTL_S:
        _cache.move_to_end(key)
        return cached[2]
    tools = ProjectTools()
    try:
        from engine.coding.assist.auto_format import detect_formatters
        from engine.coding.verification.static_checks import eslint_configured, node_bin, ruff_executable

        ruff = ruff_executable(python) if ruff_configured(root) else None
        eslint = node_bin(root, "eslint") if local and eslint_configured(root) else None
        tools = ProjectTools(ruff=(ruff, *RUFF_ARGUMENTS) if ruff else (),
                             eslint=(eslint, *ESLINT_ARGUMENTS) if eslint else (),
                             formatters=detect_formatters(root, local))
    except Exception as exc:
        logger.warning("Edit-time lint: project tools of %s not detected: %s", root, exc)
    _cache[key] = (signature, now, tools)
    _cache.move_to_end(key)
    while len(_cache) > MAX_CACHED_ROOTS:
        _cache.popitem(last=False)
    return tools


def forget_cache() -> None:
    """Tests: the next call detects again."""
    _cache.clear()


# --------------------------------------------------------------------------- #
# Running the project's linter on the new content
# --------------------------------------------------------------------------- #

async def _run_stdin(argv: list[str], text: str, cwd: Path, timeout_s: float) -> str | None:
    """Combined output of argv fed with `text` on its standard input (None: could not start or over the time cap).
    The linter gets the formatters' minimal environment (a project-local eslint never sees the engine's secrets)."""
    from engine.coding.assist.auto_format import _minimal_env

    try:
        process = await spawn.start(                    # off the loop (PERF1): after every edit
            *argv, cwd=str(cwd), env={**_minimal_env(), **NO_COLOR_ENV}, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    except (OSError, ValueError):
        return None
    try:
        output, _ = await asyncio.wait_for(process.communicate(text.encode("utf-8", errors="replace")), timeout=timeout_s)
    except asyncio.TimeoutError:
        await kill_and_reap(process)
        return None
    except asyncio.CancelledError:
        await kill_and_reap(process)                 # killed and waited for, as on a timeout (review 2026-10-29)
        raise
    return output.decode("utf-8", errors="replace")


def _already_in_diagnostics(problem: Problem) -> bool:
    """Reported by the critical diagnostics of the same result (ruff critical rules; an eslint parse error = node --check)."""
    if problem.tool == "ruff":
        return problem.code.startswith(CRITICAL_RUFF_CODES)
    return problem.code == "parse"


async def project_problems(tools: ProjectTools, root: Path, relative: str, text: str,
                           base: str | None) -> tuple[str, list[Problem]] | None:
    """
    (linter, its problems on the lines of `text` that differ from `base`; base None = a new file, every line counts)
    with the project's own configuration; None when no project linter applies to this file or it did not run.
    """
    from engine.coding.verification.static_checks import MAX_FILE_BYTES, changed_lines, parse_eslint, parse_ruff

    suffix = Path(relative).suffix.lower()
    if suffix in PYTHON_SUFFIXES and tools.ruff:
        name, argv, parse = "ruff", [*tools.ruff, relative, "-"], parse_ruff
    elif suffix in ESLINT_SUFFIXES and tools.eslint:
        name, argv, parse = "eslint", [*tools.eslint, relative], parse_eslint
    else:
        return None
    if len(text) > MAX_FILE_BYTES:
        return None
    output = await _run_stdin(argv, text, root, LINT_TIMEOUT_S)
    if output is None:
        return None
    lines = changed_lines(base, text)
    kept = [p for p in parse(output, relative)
            if (lines is None or p.line in lines) and not _already_in_diagnostics(p)]
    return name, kept[:MAX_KEPT]


def lint_note(problems: list[Problem]) -> str:
    """The lines appended to the tool result ("" when nothing new)."""
    if not problems:
        return ""
    count = len(problems)
    lines = [f"{count} new lint problem{'s' if count != 1 else ''} on the lines you wrote (project rules), fix them:"]
    lines += [f"  {p.text()}" for p in problems[:NOTE_PROBLEMS]]
    if count > NOTE_PROBLEMS:
        lines.append(f"  ... and {count - NOTE_PROBLEMS} more (the static checks after your edits list them)")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The hook of the write tools
# --------------------------------------------------------------------------- #

def _agent_settings(context):
    return getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)


def _project_relative(context, path: Path) -> tuple[Path | None, str]:
    """(project root, path relative to it) when the file is inside the open project, else (None, "")."""
    root = getattr(context, "project_root", None)
    if root is None:
        return None, ""
    try:
        root = Path(root).resolve()
        return root, Path(path).resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return None, ""


def _turn_original(context, path: Path, before: str | None) -> str | None:
    """The file as it was before the turn's first write (restore point), else before this edit; None = a new file."""
    store = getattr(getattr(context, "services", None), "checkpoints", None)
    if store is not None:
        try:
            known, raw = store.turn_original(context.conversation_id, path)
        except Exception as exc:
            logger.debug("Turn original of %s not read: %s", path, exc)
            known, raw = False, None
        if known:
            return None if raw is None else decode_text(raw)[0]
    return before


async def _format(context, root: Path, path: Path, original: str | None, after: str,
                  tools: ProjectTools) -> tuple[str, int, str]:
    """(content now on disk, lines changed, note): the project's formatter on the turn's hunks of this file."""
    from engine.coding.assist.auto_format import format_turn

    services: PermissionsSandbox = context.services
    registry = services.file_reads
    conversation_id = context.conversation_id
    report = await asyncio.to_thread(
        format_turn, root, [(path, original)], formatters=tools.formatters,
        record_version=lambda written, data: registry.record(conversation_id, written, data),
        is_stale=lambda written: registry.changed_since_read(conversation_id, written))
    if not report.formatted:
        return after, 0, ""
    try:
        text = read_text_file(path)[0]
    except OSError:
        return after, 0, ""
    lines = report.formatted[0][1]
    note = (f"Formatted with {report.formatters[0]} (project style): {lines} line{'s' if lines != 1 else ''} of this "
            "turn's edits changed; the numbered lines above show the formatted code.")
    return text, lines, note


_seen: "weakref.WeakKeyDictionary[object, set]" = weakref.WeakKeyDictionary()


def _record_evidence(context, name: str, relative: str, problems: list[Problem], duration_s: float) -> None:
    """The edit-time lint run in the turn's verification evidence (counts the problems not reported earlier)."""
    from engine.coding.verification.evidence import RunRecord
    from engine.coding.verification.loop_hooks import session_for

    session = session_for(context)
    if session is None:
        return
    seen = _seen.setdefault(session, set())
    fresh = {p.key() for p in problems} - seen
    seen |= fresh
    session.evidence.record(RunRecord(
        kind="lint", source="edit", command=f"{name} (project rules)", selection=[relative], exit_code=0,
        duration_s=round(duration_s, 3), changed_files=list(session.changed), edit_generation=session.generation,
        counts={"new_warnings_on_changed_lines": len(fresh), "problems": len(problems)},
        note=f"{len(problems)} problem(s) of the project's lint rules on the lines written in this turn"))


async def after_write_checks(context, path: Path, before: str | None, after: str) -> EditChecks:
    """
    After a write: the formatter on the turn's hunks (agent.format_on_edit), the critical diagnostics, the project's
    linter on the changed lines (agent.edit_lint), the language server's new errors (agent.edit_lsp_diagnostics).
    `before` None = a new file. Never raises.
    """
    settings = _agent_settings(context)
    mode = str(getattr(settings, "edit_lint", MODE_PROJECT) or MODE_PROJECT).strip().lower()
    format_on = bool(getattr(settings, "format_on_edit", True))
    root, relative = _project_relative(context, path)
    tools: ProjectTools | None = None
    if root is not None and (format_on or mode != MODE_CRITICAL):
        try:
            from engine.coding.workspace.project_trust import local_tools_allowed
            local = local_tools_allowed(root, getattr(getattr(context, "services", None), "settings", None))
            python = str(getattr(settings, "python_executable", "") or "")
            tools = await asyncio.to_thread(project_tools, root, python, local)
        except Exception as exc:
            logger.warning("Edit-time lint: project tools of %s not detected: %s", root, exc)
    base = _turn_original(context, path, before)
    formatted, format_note = 0, ""
    if tools is not None and format_on and tools.formatters.get(path.suffix.lower()) is not None:
        try:
            after, formatted, format_note = await _format(context, root, path, base, after, tools)
        except Exception as exc:
            logger.warning("Edit-time formatting of %s failed: %s", path, exc)
    critical = await diagnose_file(path)
    text = format_diagnostics(critical)
    kept: list[Problem] = []
    if tools is not None and mode != MODE_CRITICAL:
        started = time.monotonic()
        try:
            found = await project_problems(tools, root, relative, after, base)
        except Exception as exc:
            logger.warning("Edit-time project lint of %s failed: %s", path, exc)
            found = None
        if found is not None:
            name, kept = found
            try:
                _record_evidence(context, name, relative, kept, time.monotonic() - started)
            except Exception as exc:
                logger.debug("Edit-time lint not recorded in the evidence: %s", exc)
            note = lint_note(kept)
            if note:
                text += "\n" + note
    lsp = await lsp_note(context, settings, root, relative, path, before, after,
                         reported_lines(critical, [p.line for p in kept]))
    if lsp:
        text += "\n" + lsp
    if format_note:
        text += "\n" + format_note
    try:
        from engine.coding.analysis.write_smells import smell_note
        smells = smell_note(path, before, after, root)
    except Exception as exc:
        logger.debug("Write smells of %s not checked: %s", path, exc)
        smells = ""
    if smells:
        text += "\n" + smells
    return EditChecks(after, text, kept, formatted)


__all__ = ["EditChecks", "ProjectTools", "after_write_checks", "forget_cache", "lint_note", "project_problems",
           "project_tools", "ruff_configured"]
