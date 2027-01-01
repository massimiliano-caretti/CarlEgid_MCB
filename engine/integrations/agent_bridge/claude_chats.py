"""
Claude Code's chats, READ ONLY: ~/.claude/projects/<escaped folder>/<session uuid>.jsonl (append-only JSONL).

Claude Code writes the chat's title again and again along the file ("custom-title" set with /rename, "ai-title"
chosen by itself), so the latest title is a few KB from the end even in a transcript of 600 MB: the listing reads
each file from its end (TAIL_BUDGET at most) and, when the file grew, only the bytes appended since (FileMemory).
The messages are read from the end too: the main thread's "user" / "assistant" entries (a subagent's sidechain, a
meta entry, a compaction summary and the tool results are left out; a tool call is one line "> Name: what", as the
import shows it: engine/integrations/external_import/claude_history.py).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from engine.integrations.agent_bridge import live
from engine.integrations.agent_bridge.transcripts import (
    Chat, FileMemory, Message, entry, epoch, lines_backward, lines_forward, one_line,
)

AGENT = "claude"
TAIL_BUDGET = 8 * 1024 * 1024           # bytes read from the end of a file for its title
AFTER_AI_TITLE = 1024 * 1024            # once an ai-title is found, this much more for a custom-title above it
HEAD_BUDGET = 1024 * 1024               # an untitled chat: its first message, read from the start
READ_BUDGET = 96 * 1024 * 1024          # bytes read from the end for the last messages
TITLE_LINE = re.compile(rb'"type":\s*"(?:custom-title|ai-title|summary)"')
MESSAGE_LINE = re.compile(rb'"type":\s*"(?:user|assistant)"')
ESCAPED = re.compile(r"[^A-Za-z0-9]")
_memory = FileMemory()


def _files(home: Path) -> list[tuple[Path, os.stat_result]]:
    """The session files, one per session (a session copied into two project folders: the newest copy)."""
    base = home / "projects"
    chosen: dict[str, tuple[Path, os.stat_result]] = {}
    try:
        folders = [item.path for item in os.scandir(base) if item.is_dir()]
    except OSError:
        return []
    for folder in folders:
        try:
            items = [item for item in os.scandir(folder) if item.name.endswith(".jsonl") and item.is_file()]
        except OSError:
            continue
        for item in items:
            try:
                stat = item.stat()
            except OSError:
                continue
            stem = item.name[:-6]
            if stem not in chosen or chosen[stem][1].st_mtime_ns < stat.st_mtime_ns:
                chosen[stem] = (Path(item.path), stat)
    return list(chosen.values())


def launch_folder(project_folder: str, cwd: str) -> str:
    """
    The folder the chat was started in: Claude Code keeps a session under that folder's escaped name (every character
    other than a letter or a digit becomes "-") and finds it again only from there, while the entries' cwd follows
    the session's `cd`. The entries' cwd or one of its parents whose escaped name is the project folder; else cwd.
    """
    if not cwd:
        return ""
    for folder in (Path(cwd), *Path(cwd).parents):
        if ESCAPED.sub("-", str(folder)) == project_folder:
            return str(folder)
    return cwd


def _real(item: dict) -> bool:
    return not (item.get("isSidechain") or item.get("isMeta") or item.get("isCompactSummary")
                or item.get("isVisibleInTranscriptOnly"))


def _text(item: dict) -> str:
    from engine.integrations.external_import.claude_history import message_text

    message = item.get("message") if isinstance(item.get("message"), dict) else {}
    return message_text(message.get("content"), str(item.get("type")))


def _scan(path: Path, start: int) -> dict:
    """The title fields, the folder and the last time read from the end of the file (never before `start`)."""
    found: dict = {}
    spent, ai_at = 0, -1
    for line in lines_backward(path, TAIL_BUDGET, start=start):
        spent += len(line) + 1
        if "custom" in found:                       # the owner's title wins: only the last message is still looked for
            if MESSAGE_LINE.search(line):
                item = entry(line)
                if item and _real(item):
                    found["last"], found["cwd"] = epoch(item.get("timestamp")), str(item.get("cwd") or "")
                    break
            continue
        if TITLE_LINE.search(line):
            item = entry(line) or {}
            kind = item.get("type")
            if kind == "custom-title" and isinstance(item.get("customTitle"), str) and item["customTitle"].strip():
                found["custom"] = item["customTitle"]
                if "last" in found:
                    break
                continue
            if kind == "ai-title" and isinstance(item.get("aiTitle"), str) and "ai" not in found:
                found["ai"], ai_at = item["aiTitle"], spent
            elif kind == "summary" and isinstance(item.get("summary"), str):
                found.setdefault("summary", item["summary"])
        elif "last" not in found and MESSAGE_LINE.search(line):
            item = entry(line)
            if item and _real(item):
                found["last"] = epoch(item.get("timestamp"))
                found["cwd"] = str(item.get("cwd") or "")
        if ai_at >= 0 and spent - ai_at > AFTER_AI_TITLE and "last" in found:
            break
    return found


def _first_user(path: Path) -> tuple[str, str]:
    """(the first typed message, the folder) of a chat with no title, read from its start."""
    for _, line in lines_forward(path, HEAD_BUDGET):
        if b'"user"' not in line:
            continue
        item = entry(line)
        if item and item.get("type") == "user" and _real(item):
            text = _text(item)
            if text:
                return text, str(item.get("cwd") or "")
    return "", ""


def _info(path: Path, stat: os.stat_result) -> dict:
    known = _memory.get(path, stat)
    if known is not None and known[1] == -1:
        return known[0]
    if known is not None and 0 < known[1] < stat.st_size:              # appended: only the new bytes
        fresh = _scan(path, known[1])
        info = {**known[0], **{key: value for key, value in fresh.items() if value}}
    else:
        info = _scan(path, 0)
        if not (info.get("custom") or info.get("ai") or info.get("summary")):
            first, cwd = _first_user(path)
            info["first"] = first
            info.setdefault("cwd", cwd)
    _memory.put(path, stat, info)
    return info


def chats(home: Path) -> list[Chat]:
    """Every Claude Code chat of this computer, newest first."""
    opened = live.claude_sessions(home)
    found = []
    for path, stat in _files(home):
        try:
            info = _info(path, stat)
        except OSError:
            continue
        session = opened.get(path.stem)
        title = info.get("custom") or info.get("ai") or info.get("summary") or info.get("first") \
            or (session or {}).get("name") or path.stem[:8]
        found.append(Chat(agent=AGENT, id=path.stem, title=one_line(title), path=path,
                          cwd=launch_folder(path.parent.name, info.get("cwd") or ""),
                          updated=info.get("last") or stat.st_mtime, size=stat.st_size, open=session is not None,
                          state=(session or {}).get("status", ""),
                          extra={"window_name": (session or {}).get("name", ""), "pid": (session or {}).get("pid")}))
    return sorted(found, key=lambda chat: chat.updated, reverse=True)


def messages(chat: Chat, count: int) -> list[Message]:
    """The chat's last `count` messages, oldest first (an answer split over several entries is one message)."""
    newest_first: list[Message] = []
    for line in lines_backward(chat.path, READ_BUDGET):
        if not MESSAGE_LINE.search(line):
            continue
        item = entry(line)
        if not item or item.get("type") not in ("user", "assistant") or not _real(item):
            continue
        text = _text(item)
        if not text:
            continue                                     # a tool result: the answer goes on
        role, at = str(item["type"]), epoch(item.get("timestamp"))
        if newest_first and role == "assistant" == newest_first[-1].role:
            newest_first[-1] = Message("assistant", text + "\n\n" + newest_first[-1].text, at)
            continue
        if len(newest_first) > count:
            break
        newest_first.append(Message(role, text, at))
    return list(reversed(newest_first[:count]))
