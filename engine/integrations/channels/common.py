"""
The common definitions of the remote chat channels (engine/integrations/channels/base.py has the overview):
limits and timings, the fixed tools of a channel chat, the text helpers, the secret store of the tokens, the
errors and the states (channel, peer, inbound message and file).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.core.platform.os_support import protect_secret_file
from engine.core.i18n import msg
from engine.assistant.scheduler.schedule_rules import SCHEDULE_TYPES
from engine.core.service_views import ToolCatalogue
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.personal.scheduling import ScheduleTaskTool, schedule_property

PAIRING_TTL_S = 600
PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I
PAIRING_LENGTH = 8
MAX_PAIRING_FAILURES = 10                         # wrong codes before the pending code is dropped
MAX_INBOUND_CHARS = 4000
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
TYPING_EVERY_S = 4.5
ERROR_BACKOFF_S = (2, 5, 15, 30, 60)
CHANNEL_NOTE = "[Message sent from {channel}: you cannot use the computer from here. Answer concisely.]\n\n"
# The owner's channel (owner request 2026-11-02: "always the camera and the microphone"): the senses of the home
# computer, and nothing else of it
# no device word in it: the tool selector reads the message, and "camera" in every note opened the camera every turn
OWNER_CHANNEL_NOTE = ("[Message sent from {channel}: of the computer you can use only your senses (the tools you have "
                      "here), nothing else. Answer concisely.]\n\n")
OWNER_SENSE_TOOLS = ("look_through_camera", "listen_here")
CHANNEL_CLIENT = "channel"          # ToolContext.client of the owner's channel turn: the camera is the engine's webcam
MAX_LISTED_CHATS = 8

# Tool approved without asking in the channels paired with the owner (every other permission request is refused)
OWNER_AUTO_TOOLS = frozenset({"schedule_reminder"})

# Tools of a channel chat: web search/read, memory, calendar reading, reminders, images sent by the owner
CHANNEL_TOOL_NAMES = (
    "web_search", "fetch_webpage", "deep_research", "look_at_image_url", "locate_me",
    "remember", "recall", "forget", "search_conversations", "update_working_memory",
    "calendar_list_events", "contacts_find", "list_scheduled_tasks", "cancel_scheduled_task",
    "analyze_image",
)


# ---------------------------------------------------------------------------
# Tools of a channel chat
# ---------------------------------------------------------------------------

class ScheduleReminderTool(ScheduleTaskTool):
    """schedule_task restricted to reminders at a time (no agent tasks, no event triggers) for the remote channels."""
    name = "schedule_reminder"
    description = (
        "Schedules a REMINDER: at that time the user gets a notification with the text. Reminders at a time only (no "
        "tasks, no events). Convert 'tomorrow', 'in 2 hours' into absolute LOCAL times."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Short title"},
            "prompt": {"type": "string", "description": "Text of the reminder"},
            "schedule_type": {"type": "string", "enum": [t for t in SCHEDULE_TYPES if t not in ("event", "manual")],
                              "description": "When it runs"},
            "schedule": schedule_property(event=False),
        },
        "required": ["title", "prompt", "schedule_type", "schedule"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        schedule = arguments.get("schedule")
        if str(arguments.get("schedule_type", "")) in ("event", "manual") or (
                isinstance(schedule, dict) and schedule.get("event")):
            return ToolResult.failure("from a remote channel only reminders at a time can be scheduled")
        return await super().run({**arguments, "kind": "reminder"}, context)


def channel_tools(services: ToolCatalogue, owner: bool = False) -> list[Tool]:
    """
    Fixed tools of the channel chats: nothing that touches the computer, nothing that can enable more; the owner's
    channel also has the camera and the microphone of the home computer (OWNER_SENSE_TOOLS).
    """
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS

    tools = [tool for name in CHANNEL_TOOL_NAMES if (tool := services.tools.get(name)) is not None]
    tools.append(ScheduleReminderTool())
    tools = [t for t in tools if t.group not in COMPUTER_ACCESS_GROUPS and t.group != "files"]
    return tools + ([tool for name in OWNER_SENSE_TOOLS if (tool := services.tools.get(name)) is not None]
                    if owner else [])


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def split_plain(text: str, limit: int) -> list[str]:
    """Plain text in pieces under the limit of the channel (at newlines when possible)."""
    pieces = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        pieces.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text.strip() or not pieces:
        pieces.append(text)
    return pieces


def normalize_code(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Secrets (environment variable or protected file) and errors
# ---------------------------------------------------------------------------

class SecretStore:
    """A credential: the environment variable wins; otherwise a file readable only by this user (data/secrets)."""

    def __init__(self, secrets_dir: Path, file_name: str, env_var: str, pattern: re.Pattern | None = None,
                 invalid_message: Callable[[], str] | None = None):
        self._dir = Path(secrets_dir)
        self._file_name = file_name
        self._env_var = env_var
        self._pattern = pattern
        self._invalid_message = invalid_message or (lambda: msg("This credential does not look valid"))

    @property
    def path(self) -> Path:
        return self._dir / self._file_name

    @property
    def env_var(self) -> str:
        return self._env_var

    def source(self) -> str | None:
        if self._env_var and os.environ.get(self._env_var, "").strip():
            return "env"
        return "file" if self.path.is_file() else None

    def token(self) -> str:
        value = os.environ.get(self._env_var, "").strip() if self._env_var else ""
        if value:
            return value
        return self.stored()

    def stored(self) -> str:
        """The value of the file (sealed at rest, engine/core/platform/secret_seal.py; a plain file of before is
        read and sealed now), "" when there is none or it cannot be opened."""
        from engine.core.platform import secret_seal
        try:
            text = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        sealed, wanted = secret_seal.is_sealed(text), secret_seal.enabled()
        value = (secret_seal.unseal(self._file_name, text) or "") if sealed else text
        if value and sealed != wanted:                    # the switch changed since it was written: follow it
            try:
                self._write(secret_seal.seal(self._file_name, value) if wanted else value)
            except (OSError, ImportError) as exc:
                logging.getLogger(__name__).warning("Secret %s not converted: %s", self._file_name, exc)
        return value

    def validate(self, token: str) -> str:
        token = (token or "").strip()
        if not token or (self._pattern is not None and not self._pattern.match(token)):
            raise ValueError(self._invalid_message())
        return token

    def save(self, token: str) -> None:
        from engine.core.platform import secret_seal
        token = self.validate(token)
        self._write(secret_seal.seal(self._file_name, token) if secret_seal.enabled() else token)

    def _write(self, text: str) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self._dir, 0o700)
        temporary = self._dir / f".{self._file_name}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        protect_secret_file(temporary)
        os.replace(temporary, self.path)

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)


class ChannelApiError(RuntimeError):
    """A failed call to the service of a channel. fatal: the credentials were refused, polling stops."""

    def __init__(self, description: str, status_code: int = 0, fatal: bool = False):
        super().__init__(description)
        self.description = description
        self.status_code = status_code
        self.fatal = fatal


# ---------------------------------------------------------------------------
# State and incoming messages
# ---------------------------------------------------------------------------

@dataclass
class ChannelState:
    """Common part of the state of a channel (a row of the meta table, JSON)."""
    enabled: bool = False
    owner_user_id: str | None = None              # CarlEgid account the messages run as (None = owner without account)
    paired_at: str = ""
    pairing_hash: str = ""
    pairing_expires_at: float = 0.0
    pairing_failures: int = 0
    conversation_id: str | None = None            # the chat of CarlEgid this channel continues
    last_error: str = ""
    mirror: bool = False                          # answers given on the PC in that chat are also sent here
    follow_pc: bool = False                       # live replica: the channel follows the chat used on the PC
    task_conversation_id: str | None = None       # the chat the agent tasks of this channel run in (agent_tasks.py)
    language: str = ""                            # the paired account's app language, last seen (the bridge's own texts)

    @property
    def paired(self) -> bool:
        return False

    def pairing_pending_at(self, now: float) -> bool:
        """A one-time code is waiting and still valid at `now` (the adapter's clock: ChannelAdapter.pairing_pending)."""
        return bool(self.pairing_hash) and self.pairing_expires_at > now


@dataclass
class PeerState(ChannelState):
    """State of the generic adapters: the paired account, where to answer it, the polling cursor, options."""
    peer_id: str | None = None                    # the ONLY accepted account on the service
    peer_name: str = ""
    address: str | None = None                    # direct chat / room / address the answers go to
    cursor: str = ""                              # polling position (sync token, last UID...)
    account_name: str = ""                        # CarlEgid's own account on the service (bot name, user id...)
    options: dict = field(default_factory=dict)   # non-secret settings given in the interface

    @property
    def paired(self) -> bool:
        return self.peer_id is not None


@dataclass
class InboundFile:
    """An attachment of an incoming message, downloaded only when the message is handled."""
    name: str
    mime: str
    fetch: Callable[[], Awaitable[bytes]]
    size: int = 0

    @property
    def is_image(self) -> bool:
        return self.mime.startswith("image/")

    @property
    def is_audio(self) -> bool:
        return self.mime.startswith("audio/")


@dataclass
class Inbound:
    """An incoming message, the same for every channel."""
    sender_id: str
    address: str                                  # where an answer to this message goes
    text: str = ""
    sender_name: str = ""
    direct: bool = True                           # a private / direct chat (groups are never answered)
    from_bot: bool = False
    language: str | None = None
    files: list[InboundFile] = field(default_factory=list)
    cards: list[dict] = field(default_factory=list)       # e.g. a shared location
    pairing_text: str | None = None               # where the pairing code is looked for (default: text)
    raw: Any = None

