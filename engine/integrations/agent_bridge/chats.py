"""
The chats of both agents in one listing, one chat found by its name or id, and its last messages as text for the model
(masked, cut, newest kept). Everything here only reads.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from engine.integrations.agent_bridge import claude_chats, codex_chats
from engine.integrations.agent_bridge.transcripts import Chat, Message, cut, iso, masked, one_line

AGENTS = {"claude": claude_chats, "codex": codex_chats}
LABELS = {"claude": "Claude Code", "codex": "Codex"}
MIN_ID_PREFIX = 6
MAX_CANDIDATES = 8
QUOTES = "\"'«»“”‘’`"


def section(settings: Any) -> Any:
    return getattr(settings, "agent_bridge", None)


def enabled(settings: Any) -> bool:
    return bool(getattr(section(settings), "enabled", False))


def home_of(settings: Any, agent: str) -> Path:
    default = "~/.claude" if agent == "claude" else "~/.codex"
    return Path(str(getattr(section(settings), f"{agent}_home", "") or default)).expanduser()


def agent_names(agent: str) -> tuple[str, ...]:
    agent = (agent or "any").strip().lower()
    if agent in ("any", "all", "both", ""):
        return tuple(AGENTS)
    return (agent,) if agent in AGENTS else ()


def all_chats(settings: Any, agent: str = "any") -> list[Chat]:
    found: list[Chat] = []
    for name in agent_names(agent):
        found += AGENTS[name].chats(home_of(settings, name))
    return sorted(found, key=lambda chat: chat.updated, reverse=True)


# --------------------------------------------------------------------------- #
# One chat by name or id
# --------------------------------------------------------------------------- #

def _norm(text: str) -> str:
    return " ".join(str(text or "").strip().strip(QUOTES).casefold().split())


def resolve(settings: Any, agent: str, ref: str) -> tuple[Chat | None, list[Chat], str]:
    """
    (the chat, the other candidates, a note or the reason none was chosen). ref: the id (or its first 6+
    characters), the title / the window's name (exact, then the start, then a part of it); "" = the newest chat.
    Several chats with the same exact title: the newest, named in the note. Several partial matches: none (the
    candidates are listed so the owner, or the model, can name one).
    """
    agents = agent_names(agent)
    if not agents:
        return None, [], f"unknown agent {agent!r}: claude, codex or any"
    every = all_chats(settings, agent)
    if not every:
        return None, [], f"no {' or '.join(LABELS[name] for name in agents)} chat on this computer"
    wanted = _norm(ref)
    if not wanted:
        return every[0], [], "the most recent chat"
    by_id = [chat for chat in every if chat.id == wanted or (len(wanted) >= MIN_ID_PREFIX and chat.id.startswith(wanted))]
    if len(by_id) == 1:
        return by_id[0], [], ""

    def names(chat: Chat) -> list[str]:
        return [_norm(chat.title), _norm(chat.extra.get("window_name", ""))]
    for test in (lambda name: name == wanted, lambda name: name.startswith(wanted), lambda name: wanted in name):
        matched = [chat for chat in every if any(name and test(name) for name in names(chat))]
        if len(matched) == 1:
            return matched[0], [], ""
        if matched and all(_norm(chat.title) == _norm(matched[0].title) for chat in matched):
            return matched[0], matched[1:MAX_CANDIDATES], f"{len(matched) - 1} older chat(s) have the same name"
        if matched:
            return None, matched[:MAX_CANDIDATES], f"{len(matched)} chats match {ref!r}: name one by its id"
    return None, every[:MAX_CANDIDATES], f"no chat named {ref!r}"


# --------------------------------------------------------------------------- #
# Text for the model
# --------------------------------------------------------------------------- #

def describe(chat: Chat) -> str:
    where = f", folder {chat.cwd}" if chat.cwd else ""
    state = ""
    if chat.open:
        state = ", OPEN in a window" + (f" ({chat.state})" if chat.state else "")
    return f"{LABELS[chat.agent]} chat «{chat.title}» (id {chat.id}{where}, last activity {iso(chat.updated)}{state})"


def listing(chats: list[Chat], limit: int) -> str:
    if not chats:
        return "No chat found."
    lines = [f"{len(chats)} chat(s), newest first" + (f" (the first {limit} shown)" if len(chats) > limit else "") + ":"]
    for chat in chats[:limit]:
        flags = (" · OPEN" + (f" ({chat.state})" if chat.state else "")) if chat.open else ""
        lines.append(f"- [{chat.agent}] «{masked(chat.title)}» · id {chat.id[:13]} · {iso(chat.updated)} · "
                     f"{one_line(chat.cwd, 60) or '?'}{flags}")
    return "\n".join(lines)


def last_messages(settings: Any, chat: Chat, count: int) -> list[Message]:
    count = max(1, min(int(count or getattr(section(settings), "read_messages", 12)), 200))
    return AGENTS[chat.agent].messages(chat, count)


def transcript(settings: Any, chat: Chat, items: list[Message]) -> str:
    """The messages as text, each cut at max_message_chars, the whole cut at max_read_chars (the newest kept)."""
    options = section(settings)
    each, whole = int(getattr(options, "max_message_chars", 8000)), int(getattr(options, "max_read_chars", 40000))
    who = {"user": "user", "assistant": LABELS[chat.agent]}
    blocks: list[str] = []
    size = 0
    for left, item in zip(range(len(items), 0, -1), reversed(items)):
        mark = " (sent through the bridge)" if item.from_bridge else ""
        block = f"--- {who[item.role]}{mark} · {iso(item.at)} ---\n{masked(cut(item.text, each))}"
        if blocks and size + len(block) > whole:
            blocks.append(f"[... {left} older message(s) left out]")
            break
        blocks.append(block)
        size += len(block)
    return "\n\n".join(reversed(blocks))


def bridge_streak(items: list[Message]) -> int:
    """How many of the last user messages in a row came through the bridge (none typed by the owner in between)."""
    streak = 0
    for item in reversed(items):
        if item.role != "user":
            continue
        if not item.from_bridge:
            break
        streak += 1
    return streak


def age_s(chat: Chat) -> float:
    """Seconds since the chat's file last changed (its write time: an entry's own time may come from another clock)."""
    try:
        return max(0.0, time.time() - chat.path.stat().st_mtime)
    except OSError:
        return max(0.0, time.time() - chat.updated)
