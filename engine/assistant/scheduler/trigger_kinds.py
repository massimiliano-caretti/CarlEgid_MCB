"""
Event triggers beyond the computer and the web (the kinds event_triggers.py delegates here):

  forge   {"event": "forge", "repo": "~/code/app", "on": ["pr_opened", "mention"], "handle": "@carlegid",
           "branch": "main", "label": "bug"}
          something happened on the repository's forge, seen by POLLING its CLI (engine/integrations/forge/events.py:
          a new PR, a push to one, a review requested, a comment mentioning the handle, CI failed on the branch, a new
          issue with the label). Owner only: the CLI speaks with the owner's forge account.
  chat    {"event": "chat", "conversation_id": "<id>" | "channel": "telegram", "contains": "deploy done",
           "from": "user" | "any"}
          a new message of another chat of the same person (or of the chat a remote channel continues: owner only,
          engine/integrations/channels) contains the phrase. A cursor (the chat's last message seq) makes each message
          fire once; never the task's own chat, so its runs cannot trigger it again.

The detection returns (description or None, state) like the other kinds; the description fences the forge's text
(titles, comment bodies: anyone can write them) and the matched messages as untrusted data, never instructions.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ChannelChats, SettingsView


CHAT_ROLES = {"user": ("user",), "any": ("user", "assistant")}
CHANNEL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
MAX_CHAT_MATCHES = 10
MAX_MESSAGE_CHARS = 1500
MAX_READ_MESSAGES = 200


class TriggerConfigError(ValueError):
    """The description of the trigger is not valid (msg() text, it reaches the user)."""


# --------------------------------------------------------------------------- #
# forge
# --------------------------------------------------------------------------- #

def validate_forge(schedule: dict) -> dict[str, Any]:
    from engine.integrations.forge.events import EVENT_KINDS, clean_handle

    folder = Path(os.path.expanduser(str(schedule.get("repo") or ""))).resolve()
    if not (folder / ".git").exists():
        raise TriggerConfigError(msg("The folder is not a git repository"))
    raw = schedule.get("on") or ["pr_opened"]
    kinds = [str(kind) for kind in (raw if isinstance(raw, list) else [raw])]
    unknown = [kind for kind in kinds if kind not in EVENT_KINDS]
    if unknown or not kinds:
        raise TriggerConfigError(msg("Unknown forge event: {kind} (allowed: {allowed})", kind=", ".join(unknown),
                                     allowed=", ".join(EVENT_KINDS)))
    clean: dict[str, Any] = {"repo": str(folder), "on": list(dict.fromkeys(kinds))}
    if "mention" in kinds:
        clean["handle"] = clean_handle(schedule.get("handle"))
    if "ci_failed" in kinds:
        clean["branch"] = str(schedule.get("branch") or "").strip()
        if not clean["branch"]:
            raise TriggerConfigError(msg("A CI trigger needs the branch to watch"))
    if "issue_labeled" in kinds:
        clean["label"] = str(schedule.get("label") or "").strip()
        if not clean["label"]:
            raise TriggerConfigError(msg("An issue trigger needs the label to watch"))
    return clean


def describe_forge(schedule: dict) -> str:
    return f"when {', '.join(schedule.get('on') or [])} happens on the forge of {Path(str(schedule.get('repo'))).name}"


async def check_forge(services: SettingsView, schedule: dict, state: dict,
                      client_factory=None) -> tuple[str | None, dict]:
    """New forge events of the repository (client_factory(repo) -> ForgeClient: tests pass fakes)."""
    from engine.integrations.forge.base import ForgeError
    from engine.integrations.forge.events import describe_event, poll_events
    from engine.integrations.forge.watcher import default_client
    from engine.security.guards.injection_guard import fence_external

    repo = Path(schedule["repo"])
    try:
        client = await (client_factory or (lambda path: default_client(services, path)))(repo)
        events, new_state = await poll_events(client, schedule, state)
    except ForgeError as exc:                    # CLI missing, not signed in, network: the old state, next check
        return None, {**state, "error": str(exc)[:300]}
    if not events:
        return None, new_state
    pr_word = getattr(client, "pr_word", "PR")
    lines = "\n".join(describe_event(event, pr_word) for event in events)
    return (f"{len(events)} new forge event(s) in {repo.name} ({repo}):\n"
            f"{fence_external(lines, f'forge {repo.name}')}"), new_state


# --------------------------------------------------------------------------- #
# chat
# --------------------------------------------------------------------------- #

def validate_chat(schedule: dict) -> dict[str, Any]:
    conversation_id = str(schedule.get("conversation_id") or "").strip()
    channel = str(schedule.get("channel") or "").strip().lower()
    if bool(conversation_id) == bool(channel):
        raise TriggerConfigError(msg("A chat trigger watches one chat or one remote channel"))
    if channel and not CHANNEL_NAME.match(channel):
        raise TriggerConfigError(msg("Unknown channel: {channel}", channel=channel))
    contains = str(schedule.get("contains") or "").strip()
    if not contains:
        raise TriggerConfigError(msg("A chat trigger needs the text to look for"))
    sender = str(schedule.get("from") or "user")
    clean: dict[str, Any] = {"contains": contains[:200], "from": sender if sender in CHAT_ROLES else "user"}
    clean.update({"channel": channel} if channel else {"conversation_id": conversation_id[:64]})
    return clean


def describe_chat(schedule: dict) -> str:
    where = f"the {schedule['channel']} channel" if schedule.get("channel") else "another chat"
    return f"when a message in {where} contains \"{schedule.get('contains', '')}\""


def _watched_chat(services: ChannelChats, task: dict, restricted: bool) -> tuple[str | None, str]:
    """(the chat to read, the problem when there is none)."""
    schedule = task["schedule"]
    conversation_id = schedule.get("conversation_id")
    if schedule.get("channel"):
        if restricted:
            return None, "remote channels are available only to the owner"
        manager = getattr(services, "channels", None)
        adapter = manager.get(schedule["channel"]) if manager is not None else None
        if adapter is None:
            return None, f"unknown channel {schedule['channel']}"
        conversation_id = adapter.load_state().conversation_id
        if not conversation_id:
            return None, "the channel continues no chat yet"
    conversations = services.conversations
    conversation = conversations.get_conversation(conversation_id)
    if conversation is None or not (schedule.get("channel") or conversations.belongs_to(conversation, task["user_id"])):
        return None, "the chat no longer exists"
    if conversation_id == task.get("conversation_id"):
        return None, "a trigger never watches its own chat"
    return conversation_id, ""


def check_chat(services: ChannelChats, task: dict, state: dict, restricted: bool) -> tuple[str | None, dict]:
    """The new messages of the watched chat that contain the phrase (each message once: the seq cursor)."""
    from engine.security.guards.injection_guard import fence_external

    schedule = task["schedule"]
    conversation_id, problem = _watched_chat(services, task, restricted)
    if conversation_id is None:
        return None, {**state, "error": problem}
    roles = CHAT_ROLES[schedule.get("from") or "user"]
    if state.get("conversation_id") != conversation_id:                 # first check, or the channel moved: baseline
        rows = services.database.query("SELECT COALESCE(MAX(seq), 0) FROM messages WHERE conversation_id = ?",
                                       (conversation_id,))
        return None, {"conversation_id": conversation_id, "seq": int(rows[0][0])}
    rows = services.database.query(
        "SELECT seq, role, content FROM messages WHERE conversation_id = ? AND seq > ? AND hidden = 0 ORDER BY seq LIMIT ?",
        (conversation_id, int(state.get("seq") or 0), MAX_READ_MESSAGES))
    new_state = {"conversation_id": conversation_id, "seq": max([int(state.get("seq") or 0), *(row["seq"] for row in rows)])}
    wanted = schedule["contains"].lower()
    matched = [str(row["content"] or "")[:MAX_MESSAGE_CHARS] for row in rows
               if row["role"] in roles and wanted in str(row["content"] or "").lower()][:MAX_CHAT_MATCHES]
    if not matched:
        return None, new_state
    title = (services.conversations.get_conversation(conversation_id) or {}).get("title") or conversation_id
    where = f"the {schedule['channel']} channel" if schedule.get("channel") else f"the chat \"{title}\""
    body = "\n---\n".join(matched)
    return (f"{len(matched)} new message(s) in {where} contain \"{schedule['contains']}\" (chat id {conversation_id}):\n"
            f"{fence_external(body, 'chat message')}"), new_state
