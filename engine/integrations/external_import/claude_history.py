"""
Claude Code's chat transcripts, READ ONLY: ~/.claude/projects/<escaped folder>/<session uuid>.jsonl.

Each line is one JSON entry. Kept: the entries of type "user" and "assistant" of the main thread (a sidechain = a
subagent's own thread, a meta entry, the compaction summary and the command output Claude Code adds are noise, left
out); the titles ("custom-title" set by the owner, "ai-title", "summary"). A user entry that holds only tool results
continues the assistant's answer; an assistant answer split over several entries (one per content block) is ONE
message. Kept as text: the text blocks, a slash command as "/name args", an image as "[image]"; a tool call is one
compact line "> Name: what" (never a call: an imported chat cannot run anything); thinking blocks and the tool
results are left out (a tool result is a file's or a command's output, it may hold anything). Every text goes through
the secret masking of engine/domains/computing/sysadmin/redact.py.

Size caps: a line above MAX_LINE_BYTES (an image, a huge tool result) is skipped unread, a file above MAX_FILE_BYTES is
listed as too large, a message is cut at MAX_MESSAGE_CHARS, a session at MAX_MESSAGES. The summary of a file is kept
in memory by (size, modification time): the preview reads a big history once.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.core.i18n import msg

SOURCE = "claude_code"
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_LINE_BYTES = 2 * 1024 * 1024
MAX_MESSAGE_CHARS = 60_000
MAX_MESSAGES = 4000
MAX_FILES = 2000
TITLE_CHARS = 80
KEPT_TYPES = re.compile(rb'"type":\s*"(?:user|assistant|summary|custom-title|ai-title)"')   # a cheap filter first
SYSTEM_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
COMMAND = re.compile(r"<command-name>\s*(?P<name>[^<]*?)\s*</command-name>.*?(?:<command-args>(?P<args>.*?)</command-args>|$)",
                     re.S)
NOISE_PREFIXES = ("<local-command-stdout>", "<local-command-stderr>", "<local-command-caveat>", "Caveat: The messages below",
                  "[Request interrupted by user", "<bash-stdout>", "<bash-stderr>", "<task-notification>")
TOOL_FIELDS = ("command", "file_path", "path", "notebook_path", "pattern", "url", "query", "description", "prompt",
               "subject", "skill")

_cache: OrderedDict[tuple[str, int, int], dict[str, Any]] = OrderedDict()
_cache_lock = threading.Lock()
CACHE_ENTRIES = 4000


def iso(value: Any) -> str:
    """An ISO-8601 instant (or epoch milliseconds) in CarlEgid's UTC format, "" when unreadable."""
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            moment = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
        else:
            moment = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
            moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def masked(text: str) -> str:
    """The text with secrets (keys, passwords, tokens, credentials in URLs) and e-mail addresses masked."""
    from engine.domains.computing.sysadmin.redact import redact_text

    return redact_text(text)


def cut(text: str, limit: int | None = None) -> str:
    limit = limit or MAX_MESSAGE_CHARS
    return text if len(text) <= limit else text[:limit].rstrip() + "\n[...]"


# --------------------------------------------------------------------------- #
# One entry -> text
# --------------------------------------------------------------------------- #

def _user_text(raw: str) -> str:
    """A user's typed text without Claude Code's additions ("" for an entry that is only noise)."""
    text = SYSTEM_REMINDER.sub("", raw).strip()
    if text.startswith(NOISE_PREFIXES):
        return ""
    command = COMMAND.search(text) if "<command-name>" in text else None
    if command:
        args = (command.group("args") or "").strip()
        return f"{command.group('name')} {args}".strip()
    return text


def _tool_line(block: dict[str, Any]) -> str:
    name = str(block.get("name") or "tool")[:60]
    arguments = block.get("input") if isinstance(block.get("input"), dict) else {}
    what = next((str(arguments[key]) for key in TOOL_FIELDS if isinstance(arguments.get(key), (str, int, float))
                 and str(arguments[key]).strip()), "")
    if not what and arguments:
        what = json.dumps(arguments, ensure_ascii=False, default=str)
    what = " ".join(what.split())
    return f"> {name}: {what[:160]}" + ("..." if len(what) > 160 else "") if what else f"> {name}"


def _blocks_text(content: Any, role: str) -> str:
    """The visible text of a message's content (a string or a list of blocks)."""
    if isinstance(content, str):
        return _user_text(content) if role == "user" else content.strip()
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text" and isinstance(block.get("text"), str):
            text = _user_text(block["text"]) if role == "user" else block["text"].strip()
            if text:
                parts.append(text)
        elif kind == "image":
            parts.append("[image]")
        elif kind == "tool_use" and role == "assistant":
            parts.append(_tool_line(block))
    return "\n\n".join(parts)


def message_text(content: Any, role: str) -> str:
    """The visible text of one message's content, as the import keeps it (also the chat bridge's, agent_bridge)."""
    return _blocks_text(content, role)


# --------------------------------------------------------------------------- #
# One session file
# --------------------------------------------------------------------------- #

def _entries(path: Path):
    """The parsed entries worth reading, in file order (oversized and unrelated lines skipped unread)."""
    with path.open("rb") as handle:
        for line in handle:
            if len(line) > MAX_LINE_BYTES or not KEPT_TYPES.search(line):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                yield entry


def read_session(path: Path, listing: bool = False) -> dict[str, Any]:
    """
    {title, project, started, updated, messages: [{role, content, created_at, model}]} of one transcript (listing:
    only the title is masked, the messages are only counted).
    """
    titles: dict[str, str] = {}
    messages: list[dict[str, Any]] = []
    project = ""
    for entry in _entries(path):
        kind = entry.get("type")
        if kind == "custom-title" and isinstance(entry.get("customTitle"), str):
            titles["custom"] = entry["customTitle"]
        elif kind == "ai-title" and isinstance(entry.get("aiTitle"), str):
            titles.setdefault("ai", entry["aiTitle"])
        elif kind == "summary" and isinstance(entry.get("summary"), str):
            titles.setdefault("summary", entry["summary"])
        if kind not in ("user", "assistant") or entry.get("isSidechain") or entry.get("isMeta") \
                or entry.get("isCompactSummary") or entry.get("isVisibleInTranscriptOnly"):
            continue
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        text = _blocks_text(message.get("content"), kind)
        project = project or str(entry.get("cwd") or "")
        if not text:
            continue
        model = message.get("model") if kind == "assistant" and message.get("model") != "<synthetic>" else None
        stamp = iso(entry.get("timestamp"))
        if messages and messages[-1]["role"] == kind == "assistant":
            messages[-1]["content"] += "\n\n" + text
            messages[-1]["model"] = messages[-1]["model"] or model
            continue
        if len(messages) >= MAX_MESSAGES:
            break
        messages.append({"role": kind, "content": text, "created_at": stamp, "model": model})
    first_user = next((item["content"] for item in messages if item["role"] == "user"), "")
    title = titles.get("custom") or titles.get("ai") or titles.get("summary") or first_user or path.stem
    for item in [] if listing else messages:
        item["content"] = masked(cut(item["content"]))
    stamps = [item["created_at"] for item in messages if item["created_at"]]
    return {"title": masked(" ".join(title.split())[:TITLE_CHARS]), "project": project,
            "started": stamps[0] if stamps else "", "updated": stamps[-1] if stamps else "", "messages": messages}


def _summary(path: Path, size: int, mtime_ns: int) -> dict[str, Any]:
    """The listing row of one file, from the memory cache when the file did not change."""
    key = (str(path), size, mtime_ns)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    session = read_session(path, listing=True)
    row ={"title": session["title"], "project": session["project"], "started": session["started"],
           "updated": session["updated"], "messages": len(session["messages"])}
    with _cache_lock:
        _cache[key] = row
        while len(_cache) > CACHE_ENTRIES:
            _cache.popitem(last=False)
    return row


def _project_label(home: Path, project: str, folder: str) -> str:
    if not project:
        return folder
    try:
        return "~/" + Path(project).relative_to(home).as_posix()
    except ValueError:
        return project


def sessions(home: Path, problems: list[str]) -> list[dict[str, Any]]:
    """
    The listing rows {original_id, source, project, title, started, updated, messages, digest, path} of every
    transcript with at least one message, newest first. A session copied into two project folders is listed once.
    """
    base = home / ".claude" / "projects"
    try:
        found = [(path, path.stat()) for path in base.glob("*/*.jsonl")] if base.is_dir() else []
    except OSError:
        found = []
    found.sort(key=lambda item: item[1].st_mtime_ns, reverse=True)
    rows: dict[str, dict[str, Any]] = {}
    for path, stat in found[:MAX_FILES]:
        if stat.st_size > MAX_FILE_BYTES:
            problems.append(msg("{file}: too large to import ({size} MB)", file=f"~/.claude/projects/{path.parent.name}/"
                                f"{path.name}", size=stat.st_size // (1024 * 1024)))
            continue
        if path.stem in rows and rows[path.stem]["size"] >= stat.st_size:
            continue
        try:
            summary = _summary(path, stat.st_size, stat.st_mtime_ns)
        except OSError as exc:
            problems.append(msg("{file} could not be read: {error}", file=path.name, error=exc.strerror or exc))
            continue
        if not summary["messages"]:
            continue
        digest = hashlib.sha256(f"{path}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()
        rows[path.stem] = {**summary, "original_id": path.stem, "source": SOURCE, "digest": digest, "path": path,
                           "size": stat.st_size, "project": _project_label(home, summary["project"], path.parent.name)}
    if len(found) > MAX_FILES:
        problems.append(msg("Only the {count} most recent Claude Code transcripts are listed", count=MAX_FILES))
    return sorted(rows.values(), key=lambda row: row["updated"], reverse=True)


def conversation(row: dict[str, Any]) -> dict[str, Any]:
    """The full session of a listing row (read again from its file)."""
    return read_session(row["path"])
