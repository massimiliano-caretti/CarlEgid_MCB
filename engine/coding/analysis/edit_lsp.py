"""
Fresh language-server errors right after every write (an IDE's getDiagnostics after an edit), added to the same tool
result as the critical diagnostics and the project lint (edit_lint.after_write_checks calls lsp_note).

Sources, the first that applies (decided per write, without waiting):
  VS Code          the turn comes from the VS Code panel (context.client "vscode"), the extension pushes per-file
                   diagnostics (its editor context says pushes_file_diagnostics) and the editor shows the file (open,
                   or pushed before). The engine has no request/response channel to the extension (the extension
                   only posts and polls), so the extension PUSHES: on vscode.languages.onDidChangeDiagnostics it posts
                   the diagnostics of the changed files with the sha1 of each document's text
                   (integrations/vscode-carlegid/src/editor_context.js file_diagnostics); the store keeps the newest
                   entry per path (engine/integrations/editor_context.py) and here the entry whose hash is the written
                   content's is awaited. Content-addressed: never the diagnostics of another version of the file.
  language server  a server of the file's language ALREADY RUNNING for the project (LspManager.running: a dict lookup;
                   never started here, a start costs seconds and memory and follows the manager's own on-demand policy
                   of code_navigation / the refactor tools): didChange (didSave too when the server asks for saves),
                   then the diagnostics published (or pulled) for exactly the new content.
  neither          nothing awaited, nothing added (zero cost).

Only NEW problems: errors (agent.edit_lsp_diagnostics "warnings" adds warnings) compared with the source's diagnostics
of the content before the edit (the server's last publish for exactly that text; the editor's push with the old
text's hash) as a (severity, code, message) multiset, so a pre-existing error that moved is never repeated and an error
the edit caused anywhere in the file is reported. Without that baseline, only problems within NEAR_LINES of the lines
this edit changed. Lines the critical diagnostics or the project linter already reported in the result are skipped.
At most NOTE_PROBLEMS lines, in edit_lint's format.

Waiting: on the event loop (never blocking it), at most MAX_WAIT_S, adaptive per source (LATENCY_FACTOR x the source's
observed latency, at least MIN_WAIT_S); a timeout adds nothing.
  agent.edit_lsp_diagnostics  auto (default: errors) | warnings | off (the tool result byte-identical to before)
Never raises into the tool.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MODE_AUTO, MODE_WARNINGS, MODE_OFF = "auto", "warnings", "off"
MAX_WAIT_S = 1.5
MIN_WAIT_S = 0.3
LATENCY_FACTOR = 3.0
LATENCY_WEIGHT = 0.3                 # weight of the newest observation in the moving average
NEAR_LINES = 2
NOTE_PROBLEMS = 6
EDITOR_POLL_S = 0.05
MAX_SOURCES = 64
REPORTED_LINE = re.compile(r":(\d+)(?::\d+)?:")   # "file:12:5: ..." of the critical diagnostics


@dataclass(frozen=True)
class Found:
    """One diagnostic of either source, reduced to what the comparison and the note need."""
    line: int
    severity: str
    code: str
    message: str

    def key(self) -> tuple[str, str, str]:
        return self.severity, self.code, " ".join(self.message.split())


@dataclass
class Fetched:
    tool: str                        # "lsp:<server>" | "vscode"
    after: list[Found] | None        # None: no fresh diagnostics within the wait
    before: list[Found] | None       # diagnostics of exactly the content before the edit, None when unknown


# --------------------------------------------------------------------------- #
# Adaptive wait per source
# --------------------------------------------------------------------------- #

_latency: OrderedDict[str, float] = OrderedDict()


def wait_budget(source: str) -> float:
    """Seconds to wait for this source: MAX_WAIT_S until it was observed, then LATENCY_FACTOR x its usual latency."""
    seen = _latency.get(source)
    return MAX_WAIT_S if seen is None else min(MAX_WAIT_S, max(MIN_WAIT_S, LATENCY_FACTOR * seen))


def _observed(source: str, seconds: float) -> None:
    seen = _latency.get(source)
    _latency[source] = seconds if seen is None else (1 - LATENCY_WEIGHT) * seen + LATENCY_WEIGHT * seconds
    _latency.move_to_end(source)
    while len(_latency) > MAX_SOURCES:
        _latency.popitem(last=False)


def forget_latencies() -> None:
    """Tests: every source starts with the full budget again."""
    _latency.clear()


def _same_text(first: str, second: str) -> bool:
    """Equal up to line ends and a byte order mark (the server got the raw disk text, the edit tools the decoded one)."""
    return first == second or first.lstrip("\ufeff").replace("\r\n", "\n") == second.lstrip("\ufeff").replace("\r\n", "\n")


def text_hash(text: str) -> str:
    """The content hash both sides compute (the extension's editor_context.js textHash): LF line ends, no BOM."""
    return hashlib.sha1(text.lstrip("﻿").replace("\r\n", "\n").encode("utf-8", errors="replace")).hexdigest()


# --------------------------------------------------------------------------- #
# Source: an already running language server
# --------------------------------------------------------------------------- #

def _published_found(items: list[dict]) -> list[Found]:
    from engine.coding.lsp.protocol import SEVERITIES

    found = []
    for item in items:
        code = item.get("code")
        line = int((((item.get("range") or {}).get("start") or {}).get("line") or 0)) + 1
        found.append(Found(line, SEVERITIES.get(item.get("severity") or 1, "error"),
                           "" if code is None else str(code), str(item.get("message") or "").strip()))
    return found


async def from_language_server(root: Path, path: Path, before: str | None) -> Fetched | None:
    """The running server's diagnostics of the new content (None: no server runs for this file's language)."""
    from engine.coding.lsp import LspError, get_manager, language_for_path
    from engine.coding.lsp.protocol import path_to_uri

    language = language_for_path(path)
    client = get_manager().running(root, language) if language else None
    if client is None:
        return None
    path = path.resolve()
    uri = path_to_uri(path)
    # The client's document state (same package family; client.py may not grow): what the server has, what it published
    sent, published = client._documents.get(uri), client._diagnostics.get(uri)
    baseline = None
    if (sent is not None and before is not None and _same_text(sent[1], before)
            and client._is_fresh(uri, published)):
        baseline = _published_found(published[2])
    source = f"lsp:{client.name}:{client.root}"
    budget = wait_budget(source)
    started = time.monotonic()
    try:
        await client.sync_file(path)
        save = (client.capabilities.get("textDocumentSync") or {})
        save = save.get("save") if isinstance(save, dict) else None
        if save:
            params = {"textDocument": {"uri": uri}}
            if isinstance(save, dict) and save.get("includeText"):
                params["text"] = client._documents[uri][1]
            await client.notify("textDocument/didSave", params)
        diagnostics = await asyncio.wait_for(client.diagnostics(path, wait_s=budget), timeout=budget + 0.1)
    except (LspError, asyncio.TimeoutError, OSError, KeyError):
        return Fetched(f"lsp:{client.name}", None, baseline)
    _observed(source, time.monotonic() - started)
    after = [Found(d.line, d.severity, d.code, d.message) for d in diagnostics]
    return Fetched(f"lsp:{client.name}", after, baseline)


# --------------------------------------------------------------------------- #
# Source: VS Code's own diagnostics, pushed by the extension
# --------------------------------------------------------------------------- #

def _editor_found(items: list[dict]) -> list[Found]:
    return [Found(int(item.get("line") or 0), str(item.get("severity") or ""), str(item.get("code") or ""),
                  str(item.get("message") or "").strip()) for item in items]


async def from_editor(context, path: Path, before: str | None, after: str) -> Fetched | None:
    """VS Code's diagnostics of the written content (None: not a VS Code turn, or the editor will not push this file)."""
    if getattr(context, "client", "") != "vscode":
        return None
    store = getattr(getattr(context, "services", None), "editor", None)
    if store is None or not hasattr(store, "file_diagnostics"):
        return None
    user_id = getattr(context, "user_id", None)
    editor = store.current(user_id)
    if editor is None or not getattr(editor, "pushes_file_diagnostics", False):
        return None
    key = os.path.realpath(path)
    previous = store.file_diagnostics(user_id, key)
    if previous is None and not editor.shows(key):
        return None                                  # not open in the editor: it would never push this file
    baseline = None
    if previous is not None and before is not None and previous.hash == text_hash(before):
        baseline = _editor_found(previous.items)
    target = text_hash(after)
    budget = wait_budget("vscode")
    started = time.monotonic()
    deadline = started + budget
    while True:
        entry = store.file_diagnostics(user_id, key)
        if entry is not None and entry.hash == target:
            _observed("vscode", time.monotonic() - started)
            return Fetched("vscode", _editor_found(entry.items), baseline)
        if time.monotonic() >= deadline:
            return Fetched("vscode", None, baseline)
        await asyncio.sleep(EDITOR_POLL_S)


# --------------------------------------------------------------------------- #
# New problems and the note
# --------------------------------------------------------------------------- #

def new_problems(fetched: Fetched, changed: set[int] | None, reported: set[int], severities: tuple[str, ...]) -> list[Found]:
    """The fetched problems the edit introduced (see the module docstring), minus lines already reported."""
    wanted = [d for d in fetched.after or [] if d.severity in severities]
    if fetched.before is not None:
        remaining = Counter(d.key() for d in fetched.before if d.severity in severities)
        fresh = []
        for item in wanted:
            if remaining[item.key()] > 0:
                remaining[item.key()] -= 1
            else:
                fresh.append(item)
    elif changed is None:                            # a new file: every line is new
        fresh = wanted
    else:
        near = {line + offset for line in changed for offset in range(-NEAR_LINES, NEAR_LINES + 1)}
        fresh = [d for d in wanted if d.line in near]
    return [d for d in fresh if d.line not in reported]


def lsp_text(tool: str, relative: str, problems: list[Found], warnings: bool) -> str:
    """The lines appended to the tool result ("" when nothing new); edit_lint's format."""
    if not problems:
        return ""
    from engine.coding.verification.static_checks import Problem

    count = len(problems)
    kind = "problem" if warnings else "error"
    lines = [f"{count} new {kind}{'s' if count != 1 else ''} from the language server after this edit, fix them:"]
    lines += [f"  {Problem(tool, relative, d.line, d.code, d.message, d.severity).text()}" for d in problems[:NOTE_PROBLEMS]]
    if count > NOTE_PROBLEMS:
        lines.append(f"  ... and {count - NOTE_PROBLEMS} more")
    return "\n".join(lines)


def reported_lines(critical: list[str], lint_lines: list[int]) -> set[int]:
    """Lines the critical diagnostics and the project linter already listed in this result."""
    lines = set(lint_lines)
    for text in critical:
        match = REPORTED_LINE.search(text)
        if match:
            lines.add(int(match.group(1)))
    return lines


def edit_lsp_mode(settings) -> str:
    mode = str(getattr(settings, "edit_lsp_diagnostics", MODE_AUTO) or MODE_AUTO).strip().lower()
    return mode if mode in (MODE_AUTO, MODE_WARNINGS) else MODE_OFF


async def lsp_note(context, settings, root: Path | None, relative: str, path: Path, before: str | None, after: str,
                   reported: set[int]) -> str:
    """The language-server note of one write ("" with no source, nothing new, a timeout or mode off). Never raises."""
    mode = edit_lsp_mode(settings)
    if mode == MODE_OFF or root is None:
        return ""
    try:
        fetched = await from_editor(context, path, before, after)
        if fetched is None:
            fetched = await from_language_server(root, path, before)
        if fetched is None or fetched.after is None:
            return ""
        from engine.coding.verification.static_checks import changed_lines

        severities = ("error", "warning") if mode == MODE_WARNINGS else ("error",)
        found = new_problems(fetched, changed_lines(before, after), reported, severities)
        return lsp_text(fetched.tool, relative, found, mode == MODE_WARNINGS)
    except Exception as exc:
        logger.debug("Edit-time language-server diagnostics of %s not read: %s", path, exc)
        return ""


__all__ = ["Fetched", "Found", "edit_lsp_mode", "forget_latencies", "from_editor", "from_language_server", "lsp_note",
           "lsp_text", "new_problems", "reported_lines", "text_hash", "wait_budget"]
