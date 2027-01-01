"""
The context of the stray-message check (engine/agents/intent/stray_message.py), read from the chat without a model
call: what is in progress, whether the previous answer is waiting for an answer, the languages of the chat, and the
names of the context a message may be a copy of (folders and files, the chat title, projects, "/" commands, the
options of a recent ask_user card, memories).

All reads are bounded: one directory listing per folder (at most MAX_ENTRIES entries), the last messages only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable

from engine.agents.intent.stray_message import Match, Situation, language_of, name_key
from engine.agents.review.todos import TODO_STORE
from engine.agents.runs.task_store.common import CRASH, INTERRUPTED, STEP_LIMIT, STUCK
from engine.storage.conversation_store.rows import is_default_title
from engine.core.service_views import ChatMemory, Scheduling

MAX_ENTRIES = 400                    # entries read per folder
LONG_TURN_TOOLS = 6                  # tool results in the previous turn that make it a long working turn
RECENT_MESSAGES = 12
MAX_MATCHES = 4
_CUT_RUNS = (STEP_LIMIT, STUCK, INTERRUPTED, CRASH)

# --------------------------------------------------------------------------- #
# Messages of the chat
# --------------------------------------------------------------------------- #


def split_messages(messages: list[dict]) -> tuple[list[dict], dict | None]:
    """(the messages before the request of this turn, the request's own user message)."""
    last_user = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), None)
    if last_user is None:
        return list(messages), None
    return list(messages[:last_user]), messages[last_user]


def last_answer(earlier: list[dict]) -> dict | None:
    return next((m for m in reversed(earlier) if m.get("role") == "assistant"), None)


def card_options(message: dict | None) -> list[str]:
    """The option labels of an ask_user card ("choices" attachment) of a message."""
    labels: list[str] = []
    for attachment in (message or {}).get("attachments") or []:
        if isinstance(attachment, dict) and attachment.get("kind") == "choices":
            for question in attachment.get("questions") or [{"options": attachment.get("options") or []}]:
                for option in question.get("options") or []:
                    label = option.get("label") if isinstance(option, dict) else option
                    if label:
                        labels.append(str(label))
    return labels


def waits_for_answer(earlier: list[dict]) -> bool:
    """The previous answer closed with a question or an ask_user card: this message is its answer."""
    answer = last_answer(earlier)
    if answer is None:
        return False
    if card_options(answer):
        return True
    text = str(answer.get("content") or "").rstrip().rstrip("*_`) ").rstrip()
    return text.endswith(("?", "？"))


def _tools_of_last_turn(earlier: list[dict]) -> int:
    last_user = next((i for i in range(len(earlier) - 1, -1, -1) if earlier[i].get("role") == "user"), -1)
    return sum(1 for m in earlier[last_user + 1:] if m.get("role") == "tool")


def _quoted(text: str, limit: int = 80) -> str:
    text = " ".join(str(text or "").split())
    return f'"{text[:limit]}{"..." if len(text) > limit else ""}"'


# --------------------------------------------------------------------------- #
# What is in progress
# --------------------------------------------------------------------------- #

def work_in_progress(services: Scheduling, conversation_id: str, earlier: list[dict], previous_run: dict | None) -> str:
    """What is in progress in the chat, in a few words ("" = nothing): the todo list, background tasks, a turn cut."""
    parts: list[str] = []
    open_items = TODO_STORE.unfinished(conversation_id)
    if open_items:
        current = next((item for item in open_items if item.status == "in_progress"), open_items[0])
        count = len(open_items)
        parts.append(f"the todo list has {count} open item{'s' if count > 1 else ''}, now {_quoted(current.text)}")
    registry = getattr(services, "background_tasks", None)
    running = [task for task in (registry.tasks(conversation_id) if registry is not None else []) if task.running]
    if running:
        parts.append("background task(s) running: " + ", ".join(_quoted(task.label, 60) for task in running[:3]))
    previous_request = next((m for m in reversed(earlier) if m.get("role") == "user"), None)
    request_text = _quoted((previous_request or {}).get("content") or "")
    if previous_run is not None and previous_run.get("status") in _CUT_RUNS:
        parts.append(f"the previous turn stopped before finishing {request_text}")
    elif _tools_of_last_turn(earlier) >= LONG_TURN_TOOLS:
        parts.append(f"the previous turn was a long working turn on {request_text}")
    return "; ".join(parts)


def situation_of(services: Scheduling, conversation_id: str, earlier: list[dict], previous_run: dict | None,
                 coding: bool, interface_language: str | None) -> Situation:
    users = [str(m.get("content") or "") for m in earlier if m.get("role") == "user"][-RECENT_MESSAGES:]
    languages = [language for language in (language_of(text) for text in users) if language]
    recent = " ".join(str(m.get("content") or "")[:800] for m in earlier[-6:] if m.get("role") in ("user", "assistant"))
    return Situation(work=work_in_progress(services, conversation_id, earlier, previous_run),
                     earlier=any(m.get("role") in ("user", "assistant") for m in earlier),
                     pending_question=waits_for_answer(earlier), coding=coding, chat_languages=languages,
                     interface_language=interface_language or "", recent_text=recent[-3000:])


# --------------------------------------------------------------------------- #
# Names of the context
# --------------------------------------------------------------------------- #

def _entries(folder: Path) -> Iterable[os.DirEntry]:
    try:
        with os.scandir(folder) as listing:
            for count, entry in enumerate(listing):
                if count >= MAX_ENTRIES:
                    return
                yield entry
    except OSError:
        return


def folders_to_look_in(project_root: Any, extra_roots: Iterable[Any]) -> list[Path]:
    """The project, its parent (sibling projects), the chat's added folders; the home folder without a project."""
    folders: list[Path] = []
    for root in [project_root, *list(extra_roots or [])]:
        if root:
            path = Path(root)
            folders += [path, path.parent]
    if not folders:
        folders.append(Path.home())
    return list(dict.fromkeys(folders))


def existing_names(text: str, folders: list[Path]) -> list[Match]:
    """Folders and files called like the text (case, "_", "-" and spaces aside), or the path the text is."""
    key, found = name_key(text), []
    candidate = Path(os.path.expanduser(text.strip().strip("`'\""))) if text.strip() else None
    if candidate is not None and candidate.is_absolute() and candidate.exists():
        found.append(Match("folder" if candidate.is_dir() else "file", candidate.name, str(candidate)))
    for folder in folders:
        for entry in _entries(folder):
            if name_key(entry.name) == key or (name_key(Path(entry.name).stem) == key and not entry.is_dir()):
                kind = "folder" if entry.is_dir() else "file"
                if not any(m.detail == entry.path for m in found):
                    found.append(Match(kind, entry.name, entry.path))
    return found[:MAX_MATCHES]


def context_names(services: ChatMemory, text: str, *, conversation: dict, earlier: list[dict], user_id: str | None,
                  folders: list[Path], commands: Iterable[str]) -> list[Match]:
    """Everything of the context the text is called like (the most telling first)."""
    key = name_key(text)
    if not key:
        return []
    found = existing_names(text, folders)
    title = str(conversation.get("title") or "")
    first_user = next((str(m.get("content") or "") for m in earlier if m.get("role") == "user"), "")
    if title and not is_default_title(title) and name_key(title) == key and name_key(first_user) != key:
        found.append(Match("title", title))
    projects = getattr(services, "projects", None)
    try:
        found += [Match("project", p["name"]) for p in (projects.list(user_id) if projects else [])
                  if name_key(p.get("name") or "") == key]
    except Exception:                                    # a help: no project names
        pass
    head = key.split()[0] if key.split() else ""
    if head in set(commands):
        found.append(Match("command", "/" + head))
    for message in reversed(earlier[-RECENT_MESSAGES:]):
        found += [Match("option", label) for label in card_options(message) if name_key(label) == key]
    memory = getattr(services, "long_term_memory", None)
    try:
        found += [Match("memory", str(m.get("name") or m.get("description") or ""))
                  for m in (memory.list_all(user_id) if memory is not None else [])
                  if key in (name_key(m.get("name") or ""), name_key(m.get("description") or ""))]
    except Exception:                                    # a help: no memory names
        pass
    return found[:MAX_MATCHES + 2]
