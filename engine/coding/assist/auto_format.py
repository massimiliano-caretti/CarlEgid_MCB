"""
Project-style formatting at the end of a turn (gap item 15, style drift).

A small model drifts from the project's style (quotes, line length, trailing commas, import layout). When the project
declares a formatter, the machine applies it to the code the turn wrote, and only to that code:

  detect_formatters(root)   the formatter of each language, from the project's own configuration and the tools found
                            (nothing is ever installed):
                              Python   ruff format ([tool.ruff.format], else [tool.black] -> black, else
                                       [tool.ruff] / ruff.toml / .ruff.toml -> ruff format)
                              JS / TS  prettier (a .prettierrc[.json|.yaml|.yml|.toml|.json5] or a "prettier" key in
                                       package.json; node_modules/.bin/prettier or prettier on PATH). A JavaScript
                                       prettier config is project code: prettier is not run then
                              Go       gofmt whenever it is on PATH
                              Rust     rustfmt with rustfmt.toml / .rustfmt.toml or a Cargo.toml (edition from it)
                            Executables: the project's .venv / venv / node_modules bin folders, then PATH; in a
                            project that looks cloned or downloaded the project's own ones only after the user
                            allowed them once (engine/coding/workspace/project_trust.py), else PATH only.
  format_turn(root, changes, ...)
                            for each (path, original text | None) changed in the turn: the formatter runs on the
                            CURRENT content through stdin (timeout, minimal environment, cwd = root; formatters never
                            import project code); the formatter diff is split in hunks and a hunk is applied only when
                            every line it touches was written by the turn (difflib original -> current; a new file is
                            all turn-written), so untouched legacy code is never reformatted. The result must not add
                            syntax errors (edit_guard); it is written atomically and the new version recorded, so the
                            model's next edit is not refused as stale.
  FormatReport.note()       "Formatted with black (project style): app.py (12 lines). Re-read before editing these
                            files again."

The formatter runner is injectable (tests). Never raises into the caller.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable
from engine.core.service_views import PermissionsSandbox

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 10.0
MAX_FILES = 30
MAX_FILE_BYTES = 1_000_000
NOTE_FILES = 8

PYTHON_SUFFIXES = (".py", ".pyi")
PRETTIER_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".css", ".scss", ".less", ".vue",
                     ".json", ".md", ".html", ".yaml", ".yml")
PRETTIER_CONFIGS = (".prettierrc", ".prettierrc.json", ".prettierrc.yaml", ".prettierrc.yml", ".prettierrc.toml",
                    ".prettierrc.json5")
PRETTIER_CODE_CONFIGS = (".prettierrc.js", ".prettierrc.cjs", ".prettierrc.mjs", ".prettierrc.ts", "prettier.config.js",
                         "prettier.config.cjs", "prettier.config.mjs", "prettier.config.ts")
BIN_FOLDERS = (".venv/bin", "venv/bin", ".venv/Scripts", "venv/Scripts", "node_modules/.bin")

# (argv, stdin text, cwd, timeout) -> (return code, stdout, stderr)
Runner = Callable[[list[str], str, Path, float], tuple[int, str, str]]


@dataclass(frozen=True)
class Formatter:
    name: str                     # black | ruff | prettier | gofmt | rustfmt
    argv: tuple[str, ...]         # "{path}" is replaced by the file path relative to the root
    suffixes: tuple[str, ...]

    def command(self, relative: str) -> list[str]:
        return [part.replace("{path}", relative) for part in self.argv]


@dataclass
class FormatReport:
    formatted: list[tuple[str, int]] = field(default_factory=list)     # (relative path, lines changed)
    skipped: list[tuple[str, str]] = field(default_factory=list)       # (relative path, reason)
    formatters: list[str] = field(default_factory=list)
    written: list[Path] = field(default_factory=list)

    def note(self) -> str:
        """Note for the model ("" when nothing was formatted)."""
        if not self.formatted:
            return ""
        files = ", ".join(f"{rel} ({lines} line{'s' if lines != 1 else ''})" for rel, lines in self.formatted[:NOTE_FILES])
        more = f" and {len(self.formatted) - NOTE_FILES} more" if len(self.formatted) > NOTE_FILES else ""
        names = "/".join(dict.fromkeys(self.formatters))
        return (f"Formatted with {names} (project style): {files}{more}. Only lines written in this turn were changed. "
                "Re-read before editing these files again.")


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def _executable(root: Path, name: str, local: bool = True) -> str | None:
    """The project's own program first (local=True), then PATH; local=False never returns one inside the project."""
    for folder in BIN_FOLDERS if local else ():
        for candidate in (root / folder / name, root / folder / f"{name}.exe", root / folder / f"{name}.cmd"):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    found = shutil.which(name)
    if found and not local:
        from engine.coding.workspace.project_trust import is_project_local
        return None if is_project_local(found, root) else found
    return found


def _pyproject(root: Path) -> dict:
    try:
        return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}


def _python_formatter(root: Path, local: bool = True) -> Formatter | None:
    tool = _pyproject(root).get("tool", {})
    ruff_files = [root / name for name in ("ruff.toml", ".ruff.toml") if (root / name).is_file()]
    ruff_format = isinstance(tool.get("ruff"), dict) and "format" in tool["ruff"]
    for path in ruff_files:
        try:
            ruff_format = ruff_format or "format" in tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
            pass
    order = []
    if ruff_format:
        order.append("ruff")
    if "black" in tool:
        order.append("black")
    if "ruff" in tool or ruff_files:
        order.append("ruff")
    for name in dict.fromkeys(order):
        executable = _executable(root, name, local)
        if executable is None:
            continue
        if name == "ruff":
            return Formatter("ruff", (executable, "format", "--quiet", "--stdin-filename", "{path}", "-"), PYTHON_SUFFIXES)
        return Formatter("black", (executable, "--quiet", "--stdin-filename", "{path}", "-"), PYTHON_SUFFIXES)
    return None


def _prettier_formatter(root: Path, local: bool = True) -> Formatter | None:
    if any((root / name).is_file() for name in PRETTIER_CODE_CONFIGS):
        return None                                   # executable project configuration: not run by the machine
    configured = any((root / name).is_file() for name in PRETTIER_CONFIGS)
    if not configured:
        try:
            configured = "prettier" in json.loads((root / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            configured = False
    executable = _executable(root, "prettier", local) if configured else None
    if executable is None:
        return None
    return Formatter("prettier", (executable, "--stdin-filepath", "{path}"), PRETTIER_SUFFIXES)


def _rust_formatter(root: Path) -> Formatter | None:
    cargo = root / "Cargo.toml"
    if not any((root / name).is_file() for name in ("rustfmt.toml", ".rustfmt.toml")) and not cargo.is_file():
        return None
    executable = shutil.which("rustfmt")
    if executable is None:
        return None
    edition = "2021"
    try:
        match = re.search(r'^\s*edition\s*=\s*"(\d{4})"', cargo.read_text(encoding="utf-8"), re.MULTILINE)
        edition = match.group(1) if match else edition
    except OSError:
        pass
    return Formatter("rustfmt", (executable, "--edition", edition, "--emit", "stdout"), (".rs",))


def detect_formatters(root: Path | str, local: bool = True) -> dict[str, Formatter]:
    """
    suffix -> formatter of the project (empty when none is configured or installed). Never raises.
    local=False: no program from inside the project (an untrusted cloned/downloaded one: project_trust.py).
    """
    found: dict[str, Formatter] = {}
    try:
        root = Path(root)
        gofmt = shutil.which("gofmt")
        candidates = [_python_formatter(root, local), _prettier_formatter(root, local), _rust_formatter(root),
                      Formatter("gofmt", (gofmt,), (".go",)) if gofmt else None]
        for formatter in candidates:
            for suffix in formatter.suffixes if formatter else ():
                found.setdefault(suffix, formatter)
    except Exception as exc:
        logger.warning("Formatter detection failed for %s: %s", root, exc)
    return found


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #

def _minimal_env() -> dict[str, str]:
    env = {"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1"}
    for name in ("HOME", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE"):      # tools need a home / temp (Windows too)
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def subprocess_runner(argv: list[str], text: str, cwd: Path, timeout_s: float) -> tuple[int, str, str]:
    """Default runner: the formatter reads the file from stdin and writes the result to stdout."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    completed = subprocess.run(argv, input=text.encode("utf-8"), cwd=cwd, capture_output=True, timeout=timeout_s,
                               env=_minimal_env(), creationflags=flags)
    return (completed.returncode, completed.stdout.decode("utf-8", errors="replace"),
            completed.stderr.decode("utf-8", errors="replace"))


# --------------------------------------------------------------------------- #
# Applying only to turn-written lines
# --------------------------------------------------------------------------- #

def turn_lines(original: str | None, current: list[str]) -> set[int]:
    """0-based indexes of the current lines written by the turn (blank neighbours of a deletion included)."""
    if original is None:
        return set(range(len(current)))
    written: set[int] = set()
    matcher = difflib.SequenceMatcher(None, original.splitlines(keepends=True), current, autojunk=False)
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        written.update(range(j1, j2))
        if j1 == j2:                                  # pure deletion: the blank lines around it may be normalized
            written.update(i for i in (j1 - 1, j1) if 0 <= i < len(current) and not current[i].strip())
    return written


def apply_turn_hunks(current: list[str], formatted: list[str], written: set[int]) -> tuple[list[str], int, int]:
    """
    (result lines, lines changed, hunks skipped): the formatter hunks whose current lines all belong to the turn.
    An insertion counts as the turn's when a neighbouring line is.
    """
    result: list[str] = []
    changed = skipped = 0
    matcher = difflib.SequenceMatcher(None, current, formatted, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            result.extend(current[i1:i2])
            continue
        touched = set(range(i1, i2)) if i2 > i1 else {i1 - 1, i1}
        ours = touched <= written if i2 > i1 else bool(touched & written)
        if ours:
            result.extend(formatted[j1:j2])
            changed += max(i2 - i1, j2 - j1)
        else:
            result.extend(current[i1:i2])
            skipped += 1
    return result, changed, skipped


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return path.name


def _read_exact(path: Path) -> str:
    """The text with its line ends as they are (read_text would turn CRLF into LF and the write would keep that)."""
    return path.read_bytes().decode("utf-8")


def _format_one(root: Path, path: Path, original: str | None, formatter: Formatter, runner: Runner,
                timeout_s: float) -> tuple[bytes | None, int, str, bytes]:
    """(new file bytes or None, lines changed, reason when skipped, the current bytes that were formatted).

    The formatter works on "\n" text; the result is written back in the file's own format (line endings, encoding:
    atomic_write.decode_text / encode_text), never converted to LF / UTF-8.
    """
    from engine.core.atomic_write import decode_text, encode_text, encoding_problem

    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None, 0, "file too large", b""
        raw = path.read_bytes()
    except OSError as exc:
        return None, 0, f"cannot read it ({exc.__class__.__name__})", b""
    current, fmt = decode_text(raw)
    relative = _relative(path, root)
    try:
        code, output, errors = runner(formatter.command(relative), current, root, timeout_s)
    except subprocess.TimeoutExpired:
        return None, 0, f"{formatter.name} timed out", raw
    except OSError as exc:
        return None, 0, f"{formatter.name} could not run ({exc})", raw
    if code != 0:
        first = next((line.strip() for line in (errors or output).splitlines() if line.strip()), f"exit code {code}")
        return None, 0, f"{formatter.name} failed: {first[:120]}", raw
    if not output.strip() and current.strip():
        return None, 0, f"{formatter.name} returned nothing", raw
    output = output.replace("\r\n", "\n")
    if output == current:
        return None, 0, "", raw
    lines = current.splitlines(keepends=True)
    written = turn_lines(original.replace("\r\n", "\n") if original is not None else None, lines)
    merged, changed, skipped = apply_turn_hunks(lines, output.splitlines(keepends=True), written)
    text = "".join(merged)
    if text == current:
        return None, 0, (f"only lines not written in this turn would change "
                         f"({skipped} hunk{'s' if skipped != 1 else ''})"), raw
    from engine.coding.workspace.edit_guard import check_edit
    if check_edit(path, current, text):
        return None, 0, "the partial formatting would break the syntax", raw
    problem = encoding_problem(text, fmt, path)
    if problem:
        return None, 0, problem, raw
    return encode_text(text, fmt), changed, "", raw


def format_turn(root: Path | str, changes: Iterable[tuple[Path, str | None]], *,
                runner: Runner | None = None, timeout_s: float = DEFAULT_TIMEOUT_S,
                record_version: Callable[[Path, bytes], None] | None = None,
                is_stale: Callable[[Path], str | None] | None = None,
                formatters: dict[str, Formatter] | None = None) -> FormatReport:
    """
    Formats the turn-written lines of the changed files (see the module docstring).

      changes          (path, original text | None for a new file), e.g. CheckpointStore.turn_changes()
      record_version   called with (path, written bytes) after each write (FileVersionRegistry.record of the chat)
      is_stale         a reason when the file changed outside the chat since its last read/write: it is left alone
      formatters       override of detect_formatters(root) (tests)
    Never raises.
    """
    report = FormatReport()
    try:
        root = Path(root).resolve()
        table = detect_formatters(root) if formatters is None else formatters
        if not table:
            return report
        runner = runner or subprocess_runner
        from engine.core.atomic_write import atomic_write
        for path, original in list(changes)[:MAX_FILES]:
            path = Path(path)
            formatter = table.get(path.suffix.lower())
            if formatter is None or not path.is_file():
                continue
            relative = _relative(path, root)
            stale = is_stale(path) if is_stale else None
            if stale:
                report.skipped.append((relative, "changed outside this chat"))
                continue
            data, lines, reason, current = _format_one(root, path, original, formatter, runner, timeout_s)
            if data is None:
                if reason:
                    report.skipped.append((relative, reason))
                continue
            try:
                if path.read_bytes() != current:      # changed while the formatter ran
                    report.skipped.append((relative, "changed while formatting"))
                    continue
                atomic_write(path, data)
            except OSError as exc:
                report.skipped.append((relative, f"cannot write it ({exc})"))
                continue
            if record_version is not None:
                record_version(path, data)
            report.formatted.append((relative, lines))
            report.formatters.append(formatter.name)
            report.written.append(path)
    except Exception as exc:
        logger.warning("Turn formatting failed in %s: %s", root, exc, exc_info=True)
    return report


async def format_turn_for_context(context, changes: Iterable[tuple[Path, str | None]] | None = None,
                                  timeout_s: float = DEFAULT_TIMEOUT_S) -> FormatReport:
    """
    format_turn wired to a ToolContext (turn end, off the event loop): the files changed in the turn come from the
    restore point (which already holds their originals, so undo_changes still restores them), new versions go to the
    chat's file-version registry, files changed outside the chat are left alone.
    """
    import asyncio

    root = getattr(context, "project_root", None)
    if root is None:
        return FormatReport()
    try:
        services: PermissionsSandbox = context.services
        registry = services.file_reads
        if changes is None:
            store = getattr(context.services, "checkpoints", None)
            changes = store.turn_changes(context.conversation_id) if store is not None else []
    except Exception as exc:
        logger.debug("Turn formatting skipped: %s", exc)
        return FormatReport()
    conversation_id = context.conversation_id
    # A formatter from inside a cloned/downloaded project runs only once the user allowed it (asked once)
    from engine.coding.workspace.project_trust import ensure_local_tools, is_project_local
    table = await asyncio.to_thread(detect_formatters, root)
    local = [f.argv[0] for f in table.values() if is_project_local(f.argv[0], root)]
    if local and not await ensure_local_tools(context, root, local[0]):
        table = await asyncio.to_thread(detect_formatters, root, False)
    return await asyncio.to_thread(
        format_turn, root, list(changes), timeout_s=timeout_s, formatters=table,
        record_version=lambda path, data: registry.record(conversation_id, path, data),
        is_stale=lambda path: registry.changed_since_read(conversation_id, path))
