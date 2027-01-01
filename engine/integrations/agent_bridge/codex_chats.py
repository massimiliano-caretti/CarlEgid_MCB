"""
Codex's chats (threads), READ ONLY: ~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl, the names the
owner or Codex gave them in ~/.codex/session_index.jsonl (one line per rename: the latest wins).

The messages are the events Codex records for the interface: "user_message" (what was typed, without the context
Codex adds) and "agent_message" (its answers; the progress notes and the final answer of one turn are one message).
Everything is read from the end of the file, as for Claude Code (claude_chats.py).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from engine.integrations.agent_bridge import live
from engine.integrations.agent_bridge.transcripts import (
    Chat, FileMemory, Message, entry, epoch, lines_backward, lines_forward, one_line,
)

AGENT = "codex"
TAIL_BUDGET = 2 * 1024 * 1024
HEAD_BUDGET = 4 * 1024 * 1024
READ_BUDGET = 64 * 1024 * 1024
THREAD_ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
EVENT_LINE = re.compile(rb'"type":\s*"(?:user_message|agent_message)"')
CONTEXT_LINE = re.compile(rb'"type":\s*"(?:turn_context|session_meta)"')
_memory = FileMemory()
_names: dict[str, tuple[int, int, dict[str, str]]] = {}


def names(home: Path) -> dict[str, str]:
    """{thread id: its latest name} from session_index.jsonl (read again only when it changed)."""
    path = home / "session_index.jsonl"
    try:
        stat = path.stat()
    except OSError:
        return {}
    known = _names.get(str(path))
    if known and known[0] == stat.st_size and known[1] == stat.st_mtime_ns:
        return known[2]
    found: dict[str, str] = {}
    try:
        with path.open("rb") as handle:
            for line in handle:
                item = entry(line)
                if item and isinstance(item.get("id"), str) and isinstance(item.get("thread_name"), str):
                    found[item["id"]] = item["thread_name"]
    except OSError:
        return {}
    _names[str(path)] = (stat.st_size, stat.st_mtime_ns, found)
    return found


def _files(home: Path) -> list[tuple[str, Path, os.stat_result]]:
    """(thread id, rollout file, its stat) of every thread, years / months / days walked with scandir."""
    found = []

    def folders(path: str) -> list[str]:
        try:
            return sorted(item.path for item in os.scandir(path) if item.is_dir())
        except OSError:
            return []
    for year in folders(str(home / "sessions")):
        for month in folders(year):
            for day in folders(month):
                try:
                    items = [item for item in os.scandir(day) if item.name.endswith(".jsonl")]
                except OSError:
                    continue
                for item in items:
                    match = THREAD_ID.search(item.name[:-6])
                    if not match:
                        continue
                    try:
                        found.append((match.group(1), Path(item.path), item.stat()))
                    except OSError:
                        continue
    return found


def _first_user(path: Path) -> tuple[str, str]:
    first, cwd = "", ""
    for _, line in lines_forward(path, HEAD_BUDGET):
        if not cwd and CONTEXT_LINE.search(line):
            payload = (entry(line) or {}).get("payload") or {}
            cwd = str(payload.get("cwd") or "") if isinstance(payload, dict) else ""
        elif b'"user_message"' in line:
            payload = (entry(line) or {}).get("payload") or {}
            if isinstance(payload, dict) and payload.get("type") == "user_message":
                first = str(payload.get("message") or "")
                break
    return first, cwd


def _info(path: Path, stat: os.stat_result, named: bool) -> dict:
    known = _memory.get(path, stat)
    if known is not None and known[1] == -1 and (named or "first" in known[0]):
        return known[0]
    info = dict(known[0]) if known is not None else {}
    last, cwd = 0.0, ""
    for line in lines_backward(path, TAIL_BUDGET):
        item = entry(line)
        if not item:
            continue
        last = last or epoch(item.get("timestamp"))
        if not cwd and CONTEXT_LINE.search(line) and isinstance(item.get("payload"), dict):
            cwd = str(item["payload"].get("cwd") or "")
        if last and cwd:
            break
    info["last"] = last or info.get("last") or 0.0
    info["cwd"] = cwd or info.get("cwd") or ""
    if "first" not in info and (not named or not info["cwd"]):   # once per thread: its first message, from the start
        info["first"], head_cwd = _first_user(path)
        info["cwd"] = info["cwd"] or head_cwd
    _memory.put(path, stat, info)
    return info


def chats(home: Path) -> list[Chat]:
    """Every Codex thread of this computer, newest first."""
    named, held = names(home), live.held_flocks()
    found = []
    for thread, path, stat in _files(home):
        try:
            info = _info(path, stat, thread in named)
        except OSError:
            continue
        title = named.get(thread) or info.get("first") or thread[:8]
        found.append(Chat(agent=AGENT, id=thread, title=one_line(title), path=path, cwd=info.get("cwd") or "",
                          updated=info.get("last") or stat.st_mtime, size=stat.st_size,
                          open=live.codex_open(home, thread, path, held)))
    return sorted(found, key=lambda chat: chat.updated, reverse=True)


def messages(chat: Chat, count: int) -> list[Message]:
    """The thread's last `count` messages, oldest first."""
    newest_first: list[Message] = []
    for line in lines_backward(chat.path, READ_BUDGET):
        if not EVENT_LINE.search(line):
            continue
        item = entry(line)
        payload = (item or {}).get("payload")
        if not isinstance(payload, dict) or payload.get("type") not in ("user_message", "agent_message"):
            continue
        text = str(payload.get("message") or "").strip()
        if not text:
            continue
        role, at = ("user" if payload["type"] == "user_message" else "assistant"), epoch((item or {}).get("timestamp"))
        if newest_first and role == "assistant" == newest_first[-1].role:
            newest_first[-1] = Message("assistant", text + "\n\n" + newest_first[-1].text, at)
            continue
        if len(newest_first) > count:
            break
        newest_first.append(Message(role, text, at))
    return list(reversed(newest_first[:count]))

