"""
Excerpt of a file of a chat's project, for the clickable code references of the answers (`path/file.py:42`).

Read-only and narrower than read_file, because nobody can be asked here:
  - only a file inside the chat's code folder (its worktree copy while the mode is on) or one of its added folders,
    judged on the real path (a link that leaves every folder is refused, as are '..' and outside absolute paths);
  - a path read_file would ask about (hidden entries, names of secrets: .env, id_rsa, *token*...) is refused, and so
    is a path a folder rule of the user denies or always asks about (file reads);
  - text files only, at most MAX_FILE_BYTES; the answer holds at most WINDOW_LINES lines and WINDOW_BYTES bytes
    around the referenced line(s).
Network users never reach it: the route is owner-only (engine/api/routes/chat/workspace.py).
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import ChatWorkspace, ConversationStorage, PermissionsSandbox

WINDOW_LINES = 400
WINDOW_BYTES = 200 * 1024
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PATH_LENGTH = 1024

# highlight.js names of the common source extensions ("" = plain text)
LANGUAGES = {
    "py": "python", "pyi": "python", "js": "javascript", "mjs": "javascript", "cjs": "javascript", "jsx": "javascript",
    "ts": "typescript", "tsx": "typescript", "json": "json", "html": "html", "htm": "html", "xml": "xml", "svg": "xml",
    "css": "css", "scss": "scss", "md": "markdown", "sh": "bash", "bash": "bash", "zsh": "bash", "ps1": "powershell",
    "yaml": "yaml", "yml": "yaml", "toml": "ini", "ini": "ini", "cfg": "ini", "sql": "sql", "c": "c", "h": "c",
    "cpp": "cpp", "cc": "cpp", "hpp": "cpp", "rs": "rust", "go": "go", "java": "java", "kt": "kotlin", "swift": "swift",
    "rb": "ruby", "php": "php", "r": "r", "m": "matlab", "jl": "julia", "lua": "lua", "tex": "latex", "cs": "csharp",
    "dart": "dart", "scala": "scala", "vue": "xml", "dockerfile": "dockerfile", "mk": "makefile",
}


class CodeExcerptError(Exception):
    """A refused or failed excerpt: the HTTP status and a msg() text."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


# --------------------------------------------------------------------------- #
# Which file: inside the chat's folders, never a secret, never against a rule
# --------------------------------------------------------------------------- #

def chat_roots(services: ConversationStorage, conversation: dict) -> list[Path]:
    """The folders a reference may point into: the working root first (relative paths), then the others."""
    from engine.coding.workspace.added_folders import extra_roots_for
    from engine.coding.workspace.chat_worktree import active_root, main_folder

    main = main_folder(services, conversation)
    if main is None:
        return []
    roots = [Path(os.path.realpath(active_root(services, conversation, main) or main))]
    for root in (Path(os.path.realpath(main)), *extra_roots_for(conversation, main=main)):
        if root not in roots:
            roots.append(root)
    return roots


def _refused_by_rule(services: PermissionsSandbox, user_id: str | None, conversation: dict, path: Path,
                     project_root: Path) -> bool:
    from engine.security.permissions.path_rules import ACTION_ALLOW, match_rule
    from engine.tools.framework.base import PATH_SCOPE_READ

    store = getattr(services, "path_rules", None)
    if store is None:
        return False
    decision = match_rule(store.list(user_id, conversation.get("project_id")), PATH_SCOPE_READ, path, project_root)
    return decision is not None and decision.action != ACTION_ALLOW          # deny, or ask: nobody can answer here


def resolve_reference(services: ChatWorkspace, conversation: dict, user_id: str | None, raw: str) -> tuple[Path, Path]:
    """(real file, the root it lies in) for a reference of an answer; CodeExcerptError when it is refused."""
    from engine.tools.files.files import is_sensitive_in_folder

    text = (raw or "").strip()
    if text.startswith("./"):
        text = text[2:]
    if not text or len(text) > MAX_PATH_LENGTH or "\0" in text:
        raise CodeExcerptError(400, msg("Invalid file reference"))
    roots = chat_roots(services, conversation)
    if not roots:
        raise CodeExcerptError(404, msg("This chat has no project folder"))
    candidate = Path(text) if os.path.isabs(text) else roots[0] / text
    real = Path(os.path.realpath(candidate))
    root = next((folder for folder in roots if real.is_relative_to(folder)), None)
    if root is None:
        raise CodeExcerptError(403, msg("The file is outside the project folders of the chat"))
    if is_sensitive_in_folder(candidate, root) or _refused_by_rule(services, user_id, conversation, real, roots[0]):
        raise CodeExcerptError(403, msg("This file can only be read by asking CarlEgid in the chat"))
    if not real.is_file():
        raise CodeExcerptError(404, msg("File not found in the project"))
    return real, root


# --------------------------------------------------------------------------- #
# What to show: the lines around the reference, capped
# --------------------------------------------------------------------------- #

def line_window(line: int | None, end: int | None) -> tuple[int, int, int, int]:
    """(first, last) lines to read and the (first, last) target lines, at most WINDOW_LINES in all."""
    if line is None:
        return 1, WINDOW_LINES, 0, 0
    target_end = min(max(end or line, line), line + WINDOW_LINES - 1)
    before = min(line - 1, (WINDOW_LINES - (target_end - line + 1)) // 2)
    first = line - before
    return first, first + WINDOW_LINES - 1, line, target_end


def _read_lines(path: Path, first: int, last: int) -> tuple[list[bytes], int]:
    """The raw lines first..last (1-based) and the file's line count; UTF-16 files are converted to UTF-8 first."""
    from engine.tools.files.files import is_utf16_text

    if is_utf16_text(path):
        lines = [line.encode("utf-8") for line in path.read_bytes().decode("utf-16").splitlines(keepends=True)]
        return lines[first - 1:last], len(lines)
    picked, total = [], 0
    with path.open("rb") as handle:
        for total, raw in enumerate(handle, 1):
            if first <= total <= last:
                picked.append(raw)
    return picked, total


def _within_bytes(lines: list[bytes]) -> tuple[list[bytes], bool]:
    """The lines that fit WINDOW_BYTES (the first one cut at a character boundary when it alone is larger)."""
    kept, size = [], 0
    for raw in lines:
        if size + len(raw) > WINDOW_BYTES:
            if not kept:
                kept.append(raw[:WINDOW_BYTES].decode("utf-8", "ignore").encode("utf-8"))
            return kept, True
        kept.append(raw)
        size += len(raw)
    return kept, False


def language_of(path: Path) -> str:
    name = path.name.lower()
    return LANGUAGES.get(name if "." not in name else name.rsplit(".", 1)[1], "")


def read_excerpt(services: ChatWorkspace, conversation: dict, user_id: str | None, raw_path: str,
                 line: int | None = None, end: int | None = None) -> dict:
    """The excerpt answer of GET /api/conversations/{id}/code; CodeExcerptError when refused or unreadable."""
    from engine.tools.files.files import display_bytes, is_utf16_text, looks_binary

    path, root = resolve_reference(services, conversation, user_id, raw_path)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise CodeExcerptError(413, msg("File too large"))
        if not is_utf16_text(path) and looks_binary(path):
            raise CodeExcerptError(415, msg("Not a text file"))
        first, last, target, target_end = line_window(line, end)
        lines, total = _read_lines(path, first, last)
    except (OSError, UnicodeDecodeError) as exc:
        raise CodeExcerptError(404, msg("File not found in the project")) from exc
    if target and target > max(total, 1):
        raise CodeExcerptError(400, msg("Line {line} is past the end: the file has {total} lines", line=target, total=total))
    lines, truncated = _within_bytes(lines)
    shown, _ = display_bytes(b"".join(lines))
    last_shown = first + len(lines) - 1 if lines else 0
    return {"path": path.relative_to(root).as_posix(), "root": str(root), "start": first if lines else 0,
            "end": last_shown, "line": target, "line_end": min(target_end, last_shown) if target else 0,
            "language": language_of(path), "text": shown.decode("utf-8", "replace"), "total_lines": total,
            "truncated": truncated}
