"""
The turn a replay starts from (SG-4): found in its chat from any of its messages (the request or an answer), with what
running it again needs (ReplaySource) and the turn's messages and run record (snapshot.py reads them).

  request      the user message that started the turn (a message written while the agent worked belongs to the
               running turn), its text as saved
  model        the model that answered (the answer's own), else the run's, the request's option, the chat's
  options      the request options the run recorded (task store); never full access or a turn's tool dialect
  chat         the chat's settings a turn reads (folder, project, persona, plan / permission mode, toolbox...)
  attachments  the request's files (copied into the new chat when the replay starts) and its file-less cards
  decisions    the original permission outcome of every action (tool + arguments): allowed (it ran) or denied
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from engine.agents.loop.language_check import INTERJECTION
from engine.agents.runs.task_store.common import action_signature
from engine.core.service_views import ConversationStorage, Scheduling

SOURCE_FORMAT = 1
# The request options a replay carries over (task_runs.options, turn_journal.turn_options and the run's extras)
REPLAYED_OPTIONS = ("think", "profile", "effort", "language", "persona", "output_style", "voice_mode", "plan_mode",
                    "hints", "freeze_memory", "autonomous", "harness", "seed", "verification", "use_memory",
                    "read_only", "computer_access")
# The chat's settings the new chat gets (ConversationStore UPDATABLE fields a turn reads)
CHAT_SETTINGS = ("profile", "code_folder", "persona", "plan_mode", "hints_mode", "knowledge_collection",
                 "documents_only", "extra_folders", "toolbox", "permission_mode", "fast_mode")


# --------------------------------------------------------------------------- #
# The source of a replay
# --------------------------------------------------------------------------- #

@dataclass
class ReplaySource:
    """Everything a replay needs, serializable (a pinned case keeps it: the original chat may be gone by then)."""

    request: str
    model: str | None = None
    options: dict[str, Any] = field(default_factory=dict)
    chat: dict[str, Any] = field(default_factory=dict)
    project_id: str | None = None
    title: str = ""
    attachments: list[dict] = field(default_factory=list)       # {name, path, kind} of the request's files
    cards: list[dict] = field(default_factory=list)             # the request's file-less cards (a shared location)
    allowed: list[str] = field(default_factory=list)            # action signatures the original turn ran
    denied: list[str] = field(default_factory=list)             # action signatures it was refused
    conversation_id: str | None = None                          # the original chat and turn (None: unknown)
    message_id: str | None = None
    earlier_messages: int = 0                                   # messages before the turn in the original chat
    recorded_options: bool = True                               # False: an older turn, its options were not stored
    format: int = SOURCE_FORMAT

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReplaySource":
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        return cls(**known)


@dataclass
class FoundTurn:
    """A turn of a chat: its request message, every message of the turn, and its run record (None: an older turn)."""

    conversation: dict[str, Any]
    start: dict[str, Any]
    messages: list[dict[str, Any]]
    run: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    earlier_messages: int = 0

    @property
    def answers(self) -> list[dict[str, Any]]:
        return [m for m in self.messages if m["role"] == "assistant"]


# --------------------------------------------------------------------------- #
# Finding the turn
# --------------------------------------------------------------------------- #

def _starts(messages: list[dict]) -> list[dict]:
    return [m for m in messages if m["role"] == "user" and not str(m.get("content") or "").startswith(INTERJECTION)]


def find_turn(services: ConversationStorage, conversation_id: str, message_id: str, user_id: str | None,
              store: Any = None) -> FoundTurn | None:
    """The turn holding this message in the user's own chat; None when the chat is not the user's or has no such turn.
    store: the task store (None: the turn is read from the transcript alone)."""
    conversation = services.conversations.get_conversation(conversation_id)
    if not services.conversations.belongs_to(conversation, user_id):
        return None                                   # never another user's chat
    messages = services.conversations.list_messages(conversation_id)
    target = next((m for m in messages if m["id"] == message_id), None)
    if target is None:
        return None
    starts = _starts(messages)
    before = [m for m in starts if m["seq"] <= target["seq"]]
    if not before:
        return None
    start = before[-1]
    following = [m["seq"] for m in starts if m["seq"] > start["seq"]]
    end = following[0] if following else None
    turn = [m for m in messages if m["seq"] >= start["seq"] and (end is None or m["seq"] < end)]
    run, events = None, []
    if store is not None:
        runs = [r for r in store.runs(conversation_id) if r.get("request_message_id") == start["id"]]
        run = runs[-1] if runs else None
        events = store.events(run["id"]) if run is not None else []
    return FoundTurn(conversation=conversation, start=start, messages=turn, run=run, events=events,
                     earlier_messages=sum(1 for m in messages if m["seq"] < start["seq"]))


def turn_store(services: Scheduling) -> Any:
    """The task store of the engine (None without one: older turns are read from the transcript)."""
    return getattr(services, "task_store", None)


# --------------------------------------------------------------------------- #
# What running it again needs
# --------------------------------------------------------------------------- #

def _decisions(turn: FoundTurn) -> tuple[list[str], list[str]]:
    """(allowed, denied) action signatures: the calls of the turn's answers with their outcome. The run's tool events
    say which were denied (by call id); without a run, a call with a result that ran is allowed, the others unknown."""
    denied_ids = {e.get("call_id") for e in turn.events if e.get("kind") == "tool" and e.get("denied")}
    ran_ids = {e.get("call_id") for e in turn.events if e.get("kind") == "tool" and not e.get("denied")}
    results = {m.get("tool_call_id"): m for m in turn.messages if m["role"] == "tool"}
    allowed, denied = [], []
    for answer in turn.answers:
        for call in answer.get("tool_calls") or []:
            signature = action_signature(str(call.get("name") or ""), call.get("arguments") or {})
            if call.get("id") in denied_ids:
                denied.append(signature)
            elif call.get("id") in ran_ids or (results.get(call.get("id")) or {}).get("tool_ok") is True:
                allowed.append(signature)
    return sorted(set(allowed)), sorted(set(denied) - set(allowed))


def source_of(turn: FoundTurn) -> ReplaySource:
    """The ReplaySource of a found turn."""
    conversation, start, run = turn.conversation, turn.start, turn.run or {}
    options = dict(run.get("options") or {})
    answered_by = next((m.get("model") for m in reversed(turn.answers) if m.get("model")), None)
    files = [a for a in start.get("attachments") or [] if isinstance(a, dict) and a.get("path")]
    cards = [a for a in start.get("attachments") or [] if isinstance(a, dict) and not a.get("path")]
    allowed, denied = _decisions(turn)
    return ReplaySource(
        request=str(start.get("content") or ""),
        model=answered_by or run.get("model") or options.get("model") or conversation.get("model"),
        options={key: options[key] for key in REPLAYED_OPTIONS if options.get(key) is not None},
        chat={key: conversation.get(key) for key in CHAT_SETTINGS if conversation.get(key) not in (None, "", [], {})},
        project_id=conversation.get("project_id"), title=str(conversation.get("title") or ""),
        attachments=[{"name": a.get("name"), "path": a.get("path"), "kind": a.get("kind")} for a in files],
        cards=cards, allowed=allowed, denied=denied, conversation_id=conversation["id"], message_id=start["id"],
        earlier_messages=turn.earlier_messages, recorded_options=bool(options))
