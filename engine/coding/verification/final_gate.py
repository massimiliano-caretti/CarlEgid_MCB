"""
The deterministic final gate of a coding turn (agent.coding_final_gate; auto = models of size class small, <= 14B:
plan 2026-12-13 G1.5; always in a lean-mode turn, agent.coding_lean_mode). It replaces the model chain at the end of a small model's turn (the self-review note, the
independent reviewer): every check reads the record of the turn and the files, none calls a model.

When the model wants to finish, after the test verification (which already blocks a test that passed at the
baseline and now fails), it blocks on:

  command       the last project command after the last edit (run_python, run_shell, shell_session, python_session)
                failed with an error (bench 2026-12-12, task 10: a script failing with exit 1 was ignored)
  old names     a rename the request asks for ("rename X to Y", "rinomina X in Y", "X diventa Y", "move a/x.py to
                a/y.py") left the old name in the project, or the old path still there
  protected     a path the request says not to change (request_protections.py) was changed anyway (by a command:
                the write tools already refuse it)
  scope         changed files outside the request (scope_check.py), with the request's words counted as named files:
                "README" named without its extension is in scope (bench task 07: the unrelated-hunks note made the
                model revert the README the request asked for)

At most agent.coding_final_gate_rounds notes per turn; nothing is ever reverted for the model: each note asks to fix
it or to say in the final answer why it is intended. What is still open after the rounds is reported (report_lines,
in the claim check's extra lines), never dropped.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

COMMAND_TOOLS = frozenset({"run_python", "run_shell", "shell_session", "python_session"})
EXIT_CODE = re.compile(r"^Exit code: (-?\d+)", re.M)
ERROR_SIGN = re.compile(r"Traceback \(most recent call last\)|^\s*(?:[\w.]*(?:Error|Exception)\b|FAILED\b|npm ERR!|"
                        r"error(?:\[E\d+\])?:|error TS\d+)", re.M)
DEFAULT_ROUNDS = 2
MAX_LOCATIONS = 5
MAX_SCANNED_FILES = 3000
MAX_FILE_BYTES = 512_000
TEXT_SUFFIXES = frozenset({".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt",
                           ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".scala", ".jl", ".lua",
                           ".sh", ".md", ".rst", ".txt", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".json", ".html",
                           ".css", ".vue", ".svelte", ".sql"})
SKIPPED_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target",
                          ".mypy_cache", ".pytest_cache", ".tox", ".idea", ".vscode"})

# Rename requests, English and Italian: the old and the new name (identifiers or project paths)
_FILLER = (r"(?:(?:the|a|an|la|il|lo|le|gli|i|class|classe|function|funzione|method|metodo|module|modulo|file|"
           r"variable|variabile|field|campo|folder|cartella|directory|package|pacchetto|attribute|attributo|type|"
           r"tipo|name|nome)\s+|l')")
_NAME = r"`?([A-Za-z_][\w./-]*\w)`?"
RENAME = re.compile(rf"\b(?:rename|renaming|rinomina(?:re)?|move|moving|sposta(?:re)?)\s+{_FILLER}{{0,3}}{_NAME}"
                    rf"\s+(?:to|into|as|in|a|->|→)\s+{_FILLER}{{0,3}}{_NAME}", re.I)
BECOMES = re.compile(rf"{_NAME}\s+(?:diventa|becomes|->|→)\s+{_NAME}")
STOP_WORDS = frozenset({"the", "this", "that", "it", "on", "and", "file", "files", "code", "questo", "quello"})
WORD = re.compile(r"[A-Za-z_][\w-]{2,}")

FINAL_NOTE = ("[Final checks before your answer]\n{lines}\nFix each of them, or say in one line of your final answer "
              "why it is intended. Nothing is reverted for you.")


def active(loop: Any) -> bool:
    """The main coding agent's turn on a project, with the gate on for its model (never raises)."""
    try:
        config, context = loop._config, loop._ctx
        if not getattr(config, "coding", False) or getattr(context, "project_root", None) is None:
            return False
        if getattr(context, "plan_mode", False) or getattr(context, "restricted", False) \
                or getattr(context, "delegation_depth", 0):
            return False
        from engine.llm.catalogue.model_profile import on_for_size
        agent = getattr(getattr(loop._services, "settings", None), "agent", None)
        if getattr(config, "lean_mode", False):      # agent.coding_lean_mode: the gate is part of the mode
            return True
        return on_for_size(agent, "coding_final_gate", getattr(config, "model", None))
    except Exception:
        return False


def _rounds(loop: Any) -> int:
    agent = getattr(getattr(loop._services, "settings", None), "agent", None)
    try:
        return max(0, int(getattr(agent, "coding_final_gate_rounds", DEFAULT_ROUNDS)))
    except (TypeError, ValueError):
        return DEFAULT_ROUNDS


async def end_gate(loop: Any) -> bool:
    """When the model wants to finish: True = a note was added and the model goes on (at most the rounds)."""
    if not active(loop) or not getattr(loop, "modified_files", None):
        return False
    import asyncio
    try:
        lines = await asyncio.to_thread(findings, loop)
    except Exception as exc:                          # a help: never breaks the turn
        logger.warning("Final gate failed: %s", exc, exc_info=True)
        return False
    loop.final_gate_open = lines
    if not lines:
        return False
    used = int(getattr(loop, "_final_gate_rounds", 0) or 0)
    trace = getattr(loop, "_trace", None)
    if used >= _rounds(loop):
        if trace is not None:
            trace.event("final_gate_open", "; ".join(lines)[:300], problem=True)
        return False
    loop._final_gate_rounds = used + 1
    if trace is not None:
        trace.event("final_gate", "; ".join(lines)[:300], problem=False)
    loop.add_note(FINAL_NOTE.format(lines="\n".join(f"- {line}" for line in lines)))
    return True


def report_lines(loop: Any) -> list[str]:
    """What the gate still found at the end of the turn (for the final report; [] when nothing is open)."""
    return [f"Still open at the end of the turn: {line}" for line in getattr(loop, "final_gate_open", None) or []]


def findings(loop: Any) -> list[str]:
    """Every finding of the gate, one line each (blocking file reads: run off the event loop)."""
    root = Path(loop._ctx.project_root)
    request = str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")
    lines = command_failure(loop)
    renames = rename_pairs(request)
    lines += leftover_names(root, renames, tuple(getattr(loop._ctx, "request_protected", None) or ()))
    changes = turn_changes(loop)
    lines += protected_touched(root, changes, tuple(getattr(loop._ctx, "request_protected", None) or ()))
    lines += out_of_scope(loop, root, changes, request, renames)
    return lines


# --------------------------------------------------------------------------- #
# The checks
# --------------------------------------------------------------------------- #

def command_failure(loop: Any) -> list[str]:
    """The last project command after the last edit, when it failed with an error ([] otherwise)."""
    log = list(getattr(loop, "tool_log", None) or [])
    outputs = list(getattr(loop, "tool_outputs", None) or [])
    edits = [i for i in getattr(loop, "edit_log_indexes", None) or () if i < len(log)]
    start = max(edits) + 1 if edits else 0
    runs = [i for i in range(start, len(log)) if log[i][0] in COMMAND_TOOLS]
    if not runs:
        return []
    index = runs[-1]
    output = str(outputs[index]) if index < len(outputs) else ""
    code = EXIT_CODE.search(output)
    if code is None or int(code.group(1)) == 0 or not ERROR_SIGN.search(output):
        return []
    error = next((line.strip() for line in reversed(output.splitlines()) if ERROR_SIGN.search(line)), "")
    return [f"the last command after your last edit ({log[index][0]}) failed with exit code {code.group(1)}"
            + (f": {error[:160]}" if error else "")]


def rename_pairs(text: str) -> list[tuple[str, str]]:
    """(old, new) of the renames and moves the request asks for: identifiers or paths, never plain words."""
    pairs = []
    for pattern in (RENAME, BECOMES):
        for match in pattern.finditer(text or ""):
            old, new = match.group(1).rstrip("./"), match.group(2).rstrip("./")
            if old != new and _name_like(old) and _name_like(new):
                pairs.append((old, new))
    return list(dict.fromkeys(pairs))


def _name_like(name: str) -> bool:
    return len(name) >= 3 and name.lower() not in STOP_WORDS and \
        (any(c.isupper() for c in name) or any(c in name for c in "_./"))


def _is_path(name: str) -> bool:
    return "/" in name or bool(re.search(r"\.\w{1,5}$", name))


def leftover_names(root: Path, renames: list[tuple[str, str]], protected: tuple = ()) -> list[str]:
    """The old names a done rename left: an old path still there, an old identifier still used (lines that name the
    new one too, "Customer = Client" or "renamed Customer to Client", are not counted)."""
    if not renames:
        return []
    lines, files = [], None
    for old, new in renames:
        if _is_path(old):
            if (root / new).exists() and (root / old).exists():
                lines.append(f"the request moves {old} to {new}, but {old} is still there")
            if not (old.endswith(".py") and "/" in old and (root / new).exists()):
                continue
            pattern = re.compile(r"(?<![\w.])" + re.escape(old[:-3].replace("/", ".")) + r"(?![\w])")
            new_word = new[:-3].replace("/", ".") if new.endswith(".py") else new
        else:
            pattern, new_word = re.compile(r"(?<![\w])" + re.escape(old) + r"(?![\w])"), new
        files = files if files is not None else _project_files(root, protected)
        found, renamed = [], False
        for rel, text in files:
            renamed = renamed or new_word in text
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line) and new_word not in line:
                    found.append(f"{rel}:{number}")
        if found and (renamed or _is_path(old)):
            shown = ", ".join(found[:MAX_LOCATIONS]) + (f" (+{len(found) - MAX_LOCATIONS} more)"
                                                         if len(found) > MAX_LOCATIONS else "")
            lines.append(f"the request renames {old} to {new}, but {old} is still used at {shown}")
    return lines


def protected_touched(root: Path, changes, protected: tuple) -> list[str]:
    """Changed files the request says not to change."""
    if not protected or not changes:
        return []
    from engine.coding.workspace.request_protections import describe, match
    touched = []
    for rel, _original in _changed(root, changes):
        glob = match(rel, protected)
        if glob:
            touched.append(f"{rel} ({describe(glob)})")
    return [f"the request says not to change these files, but they changed: {', '.join(touched)}"] if touched else []


def out_of_scope(loop: Any, root: Path, changes, request: str, renames: list[tuple[str, str]]) -> list[str]:
    """Changed files that look outside the request: "keep it and say why, or restore it" (never reverted here)."""
    changed = _changed(root, changes)
    if not changed:
        return []
    from engine.agents.modes.requirements import files_in
    from engine.coding.assist.scope_check import unrelated_changes
    named = files_in(request)
    requirements = getattr(loop, "requirements", None)
    named += list(getattr(requirements, "request_files", None) or [])
    words = {word.lower() for word in WORD.findall(request)}
    olds = [old for old, _new in renames if not _is_path(old)]
    for rel, original in changed:
        name = Path(rel)
        if name.stem.lower() in words or name.name.lower() in words \
                or any(old in (original or "") for old in olds):
            named.append(rel)                        # "README" named, or a file the rename had to touch
    localized = _localized(loop)
    findings = unrelated_changes(root, changes, list(dict.fromkeys(named)), localized)
    if not findings:
        return []
    return ["these changed files look outside the request: " + ", ".join(f.path for f in findings)
            + " (keep a change the request needs and say why; restore the others)"]


# --------------------------------------------------------------------------- #
# Reading the turn and the project
# --------------------------------------------------------------------------- #

def turn_changes(loop: Any) -> list:
    checkpoints = getattr(loop._services, "checkpoints", None)
    if checkpoints is None:
        return []
    try:
        return list(checkpoints.turn_changes(loop._ctx.conversation_id) or [])
    except Exception as exc:
        logger.debug("Turn changes not read: %s", exc)
        return []


def _changed(root: Path, changes) -> list[tuple[str, str | None]]:
    """(project-relative path, original text) of the files really changed (put back as they were: left out)."""
    from engine.coding.assist.self_review import read_current
    result = []
    for path, original in changes or ():
        current = read_current(Path(path))
        if current is None or current == (original or ""):
            continue
        try:
            rel = Path(path).resolve().relative_to(root.resolve()).as_posix()
        except (OSError, ValueError):
            continue
        result.append((rel, original))
    return result


def _localized(loop: Any) -> list[str]:
    localization = getattr(loop, "localization", None)
    if localization is None:
        return []
    files = [c.path for c in getattr(localization, "files", None) or []]
    files += list(getattr(localization, "tests", None) or [])
    files += [r.path for r in getattr(localization, "ranges", None) or []]
    return [f for f in dict.fromkeys(files) if f]


def _project_files(root: Path, protected: tuple = ()) -> list[tuple[str, str]]:
    """(relative path, text) of the project's text files, bounded; the request's protected files are left out (the
    model may not change them, so an old name there is not its to fix)."""
    from engine.coding.workspace.request_protections import match
    found = []
    for folder, directories, names in os.walk(root):
        directories[:] = sorted(d for d in directories if d not in SKIPPED_DIRS and not d.startswith("."))
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix.lower() not in TEXT_SUFFIXES and name.upper() not in ("README", "CHANGELOG"):
                continue
            rel = path.relative_to(root).as_posix()
            if protected and match(rel, protected):
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                found.append((rel, path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
            if len(found) >= MAX_SCANNED_FILES:
                return found
    return found
