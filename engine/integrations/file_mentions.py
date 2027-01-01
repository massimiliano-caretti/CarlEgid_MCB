"""
`@file` / `@folder` mentions of the web interface's message box.

The VS Code extension reads the mentioned files itself (integrations/vscode-carlegid/src/mentions.js); the browser
cannot, so here the ENGINE lists and reads them, only inside the chat's project folder (the code folder the owner
opened for the chat):

  suggest(root, kind, query)   completion list while "@file:ma" is typed: files (or folders) of the project, best
                               match first (same ranking as the extension: name prefix, name, path)
  resolve(root, text, ...)     the mentions of a message -> "context" cards {kind, mention, label, text} (the same
                               cards the extension sends; the chat route validates and caps them again,
                               engine/integrations/channels/cards.py), plus the mentions that could not be attached

What is never listed or read: anything outside the folder (symbolic links are judged by where they really point),
the usual build / dependency folders, hidden and secret-looking files (the same test as the file tools,
engine/tools/file_tools.is_sensitive_in_folder), paths a "deny" folder rule covers for file reads, binary or huge
files. Secrets that still appear in an attached text are redacted (engine/coding/verification/security/secret_scan).

Token format (shared with the extension): `@file:src/app.py`, `@folder:src`, a value with spaces in quotes
(`@file:"my notes.md"`).
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Callable

from engine.integrations.channels.cards import MAX_CONTEXT_CARDS, MAX_CONTEXT_CHARS, MAX_CONTEXT_TOTAL_CHARS

KINDS = ("file", "folder")
EXCLUDED_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build", ".mypy_cache",
                 ".pytest_cache", ".tox", ".idea", ".ruff_cache", "target"}
MAX_LISTED_FILES = 5000
LIST_TTL_S = 10.0
MAX_SUGGESTIONS = 30
MAX_FILE_BYTES = 2_000_000
FOLDER_ENTRIES = 200
MENTION_PATTERN = re.compile(r'(^|\s)@(file|folder):(?:"([^"\n]+)"|(\S+))')

_cache: dict[str, tuple[float, list[str]]] = {}
_cache_lock = threading.Lock()


def _hidden_or_secret(path: Path, root: Path) -> bool:
    from engine.tools.files.files import is_sensitive_in_folder

    return is_sensitive_in_folder(path, root)


def list_files(root: Path) -> list[str]:
    """Relative paths ("/" separated) of the project's files, without the excluded folders and the sensitive files."""
    root = Path(os.path.realpath(root))
    key = str(root)
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < LIST_TTL_S:
            return cached[1]
    paths: list[str] = []
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith("."))
        for name in sorted(files):
            full = Path(directory) / name
            if name.startswith(".") or _hidden_or_secret(full, root) or not inside(full, root):
                continue
            paths.append(full.relative_to(root).as_posix())
            if len(paths) >= MAX_LISTED_FILES:
                break
        if len(paths) >= MAX_LISTED_FILES:
            break
    with _cache_lock:
        _cache[key] = (now, paths)
    return paths


def inside(path: Path, root: Path) -> bool:
    """True when the REAL path is the folder or inside it (a link pointing elsewhere is outside)."""
    try:
        return Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(root)))
    except (OSError, ValueError):
        return False


def _rank(path: str, query: str) -> int:
    value, wanted = path.lower(), query.lower()
    if not wanted:
        return len(value.split("/"))
    base = value.rsplit("/", 1)[-1]
    if base.startswith(wanted):
        return 0
    if wanted in base:
        return 1
    return 2 if wanted in value else -1


def rank_paths(paths, query: str, limit: int = MAX_SUGGESTIONS) -> list[str]:
    ranked = [(rank, path) for path in paths if (rank := _rank(path, query or "")) >= 0]
    ranked.sort(key=lambda item: (item[0], len(item[1]), item[1]))
    return [path for _, path in ranked[:limit]]


def folders_of(paths: list[str]) -> set[str]:
    folders: set[str] = set()
    for path in paths:
        parts = path.split("/")[:-1]
        for end in range(1, len(parts) + 1):
            folders.add("/".join(parts[:end]))
    return folders


def format_mention(kind: str, value: str) -> str:
    return f'@{kind}:"{value.replace(chr(34), "")}"' if re.search(r'[\s"]', value) else f"@{kind}:{value}"


def suggest(root: Path, kind: str, query: str) -> list[dict]:
    """Completion items [{label, detail, insert}] for "@file:<query>" / "@folder:<query>"."""
    files = list_files(root)
    if kind == "folder":
        return [{"label": f"{path.rsplit('/', 1)[-1]}/", "detail": path, "insert": format_mention("folder", path)}
                for path in rank_paths(folders_of(files), query)]
    return [{"label": path.rsplit("/", 1)[-1], "detail": path, "insert": format_mention("file", path)}
            for path in rank_paths(files, query)]


def parse_mentions(text: str) -> list[tuple[str, str]]:
    """The @file / @folder mentions of a message, in order, without duplicates: [(kind, relative path)]."""
    found: list[tuple[str, str]] = []
    for match in MENTION_PATTERN.finditer(text or ""):
        value = (match.group(3) or match.group(4) or "").rstrip(".,;:!?)]")
        item = (match.group(2), value)
        if value and item not in found:
            found.append(item)
        if len(found) >= MAX_CONTEXT_CARDS:
            break
    return found


def _read_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None                                       # binary
    return data.decode("utf-8", errors="replace")


def resolve(root: Path, text: str, denied: Callable[[Path], bool] = lambda _path: False) -> dict:
    """
    Context cards for the mentions of a message: {"cards": [...], "missing": ["@file:x", ...]}.
    denied(path): True when a folder rule forbids reading the path (the caller applies the user's rules).
    """
    from engine.coding.verification.security.secret_scan import redact_secrets

    root = Path(os.path.realpath(root))
    cards: list[dict] = []
    missing: list[str] = []
    budget = MAX_CONTEXT_TOTAL_CHARS
    for kind, value in parse_mentions(text):
        token = format_mention(kind, value)
        relative = value.strip().strip("/")
        target = root / relative if relative else root
        if (not relative and kind == "file") or not inside(target, root) or _hidden_or_secret(target, root) \
                or denied(Path(os.path.realpath(target))):
            missing.append(token)
            continue
        if kind == "file":
            content = _read_text(target) if target.is_file() else None
            label = relative
        else:
            prefix = Path(os.path.realpath(target)).relative_to(root).as_posix()
            prefix = "" if prefix == "." else prefix
            files = [path for path in list_files(root) if not prefix or path.startswith(f"{prefix}/")]
            listed = [path[len(prefix) + 1:] if prefix else path for path in files]
            content = "\n".join(listed[:FOLDER_ENTRIES] + ([f"... {len(listed) - FOLDER_ENTRIES} more files"]
                                                          if len(listed) > FOLDER_ENTRIES else [])) if listed else None
            label = f"{prefix}/" if prefix else "./"
        if not content or not content.strip() or budget < 200:
            missing.append(token)
            continue
        content, _ = redact_secrets(content)
        limit = min(MAX_CONTEXT_CHARS, budget)
        card = {"kind": "context", "mention": kind, "label": label[:120], "text": content[:limit]}
        if len(content) > limit:
            card["truncated"] = True
        budget -= len(card["text"])
        cards.append(card)
    return {"cards": cards, "missing": missing}
