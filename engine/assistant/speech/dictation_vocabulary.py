"""
The vocabulary of a dictation (engine/assistant/speech/code_dictation.py): what a transcription is fixed to.

  custom words      speech.custom_words of the settings (the user's own names, any chat)
  project symbols   the chat's code folder (owner only): the function / class names and file names of the repository
                    index when a complete build exists (never started from here), else a cheap bounded scan of the
                    folder (MAX_SCAN_FILES source files, the first SCAN_BYTES of each); cached per folder SCAN_TTL_S
  chat code spans   the `code` spans of the chat's last RECENT_MESSAGES messages

Blocking (file system, SQLite): call vocabulary_for in a thread.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from engine.assistant.speech.code_dictation import Vocabulary, looks_like_symbol

logger = logging.getLogger(__name__)

MAX_SYMBOLS = 6000
MAX_SCAN_FILES = 1500
SCAN_BYTES = 64 * 1024
SCAN_TTL_S = 120.0
RECENT_MESSAGES = 30
MIN_SYMBOL_LENGTH = 3
SOURCE_SUFFIXES = frozenset({".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".c", ".h",
                             ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".sh", ".lua", ".dart", ".scala"})
SKIPPED_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "env", "dist", "build", "target",
                          ".mypy_cache", ".pytest_cache", ".tox", ".idea", ".vscode", "vendor", "site-packages"})
_DEFINITION = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|fn|func|interface|struct|enum|type|"
                         r"const|let|var|pub\s+fn)\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)
_CODE_SPAN = re.compile(r"`([^`\n]{2,80})`")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*")

_scan_cache: dict[str, tuple[float, list[str]]] = {}
_scan_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

def custom_words(settings: Any) -> list[str]:
    words = getattr(getattr(settings, "speech", None), "custom_words", None) or []
    return [str(word).strip() for word in words if str(word or "").strip()]


def _from_index(root: Path) -> list[str] | None:
    """Symbol and file names of a complete repository index (None: no complete build, scan instead)."""
    try:
        from engine.coding.repo_index import existing_index

        index = existing_index(root)
        if index is None:
            return None
        names = [row[0] for row in index.query(
            "SELECT DISTINCT name FROM symbols WHERE length(name) >= ? LIMIT ?", (MIN_SYMBOL_LENGTH, MAX_SYMBOLS))]
        paths = [row[0] for row in index.query("SELECT path FROM files LIMIT ?", (MAX_SYMBOLS,))]
    except Exception as exc:                              # the index is a help: a scan replaces it
        logger.debug("Dictation vocabulary: repository index not read: %s", exc)
        return None
    return names + [Path(path).name for path in paths]


def _scan(root: Path) -> list[str]:
    """Definitions and file names of a bounded walk of the folder."""
    found: list[str] = []
    files = 0
    for folder, directories, names in os.walk(root):
        directories[:] = [d for d in directories if d not in SKIPPED_DIRS and not d.startswith(".")]
        for name in names:
            path = Path(folder) / name
            if path.suffix.lower() not in SOURCE_SUFFIXES:
                continue
            found.append(name)
            files += 1
            try:
                with open(path, "rb") as handle:
                    text = handle.read(SCAN_BYTES).decode("utf-8", errors="ignore")
            except OSError:
                continue
            found.extend(_DEFINITION.findall(text))
            if files >= MAX_SCAN_FILES or len(found) >= MAX_SYMBOLS:
                return found
    return found


def project_symbols(root: Path | str | None) -> list[str]:
    """The project's identifiers (cached per folder for SCAN_TTL_S)."""
    if not root or not Path(root).is_dir():
        return []
    key = str(Path(root).resolve())
    now = time.monotonic()
    with _scan_lock:
        cached = _scan_cache.get(key)
        if cached and now - cached[0] < SCAN_TTL_S:
            return cached[1]
    names = _from_index(Path(key))
    if names is None:
        names = _scan(Path(key))
    unique = [name for name in dict.fromkeys(names) if len(name) >= MIN_SYMBOL_LENGTH][:MAX_SYMBOLS]
    with _scan_lock:
        _scan_cache[key] = (now, unique)
    return unique


def chat_code_spans(messages: list[dict]) -> list[str]:
    """Identifiers inside the `code` spans of the last messages."""
    found: list[str] = []
    for message in (messages or [])[-RECENT_MESSAGES:]:
        for span in _CODE_SPAN.findall(str(message.get("content") or "")):
            found.extend(word for word in _IDENTIFIER.findall(span)
                         if len(word) >= MIN_SYMBOL_LENGTH and (looks_like_symbol(word) or span.strip() == word))
    return list(dict.fromkeys(found))


# --------------------------------------------------------------------------- #
# The vocabulary of one dictation
# --------------------------------------------------------------------------- #

def code_folder(conversation: dict | None, owner: bool) -> Path | None:
    """The chat's open code folder (owner only): the dictation is a code dictation there."""
    folder = (conversation or {}).get("code_folder") if owner else None
    return Path(folder) if folder and Path(folder).is_dir() else None


def vocabulary_for(settings: Any, conversations: Any, conversation: dict | None, owner: bool) -> Vocabulary:
    """Custom words, the project's symbols (owner, code folder) and the chat's code spans."""
    symbols: list[str] = []
    if conversation is not None:
        symbols += project_symbols(code_folder(conversation, owner))
        try:
            symbols += chat_code_spans(conversations.list_messages(conversation["id"]))
        except Exception as exc:                          # a help only: the dictation goes on without them
            logger.debug("Dictation vocabulary: chat messages not read: %s", exc)
    return Vocabulary(symbols=list(dict.fromkeys(symbols))[:MAX_SYMBOLS], custom=custom_words(settings))
