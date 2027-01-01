"""
What one turn knows for its delegations (DelegationTurn), built once by the chat runner and attached to the turn's
ToolContext (ToolContext.delegation); the sub-agents' contexts carry the same object one level deeper.

It holds the user's side of the turn (request verbatim, attached files, the two earlier user messages, language,
effort), a getter of the Intent Contract (computed by the loop after this object exists: read when a delegation
starts), the agents offered by engine/domains/framework/on_demand.py, the outcome of every delegation of the turn and the
resumable runs (agent.delegation_resume; a later turn restores them from engine/agents/delegation/run_records.py). Nothing here reaches a prompt by itself.
"""

from __future__ import annotations

import itertools
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.core.service_views import ConversationStorage
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

EARLIER_MESSAGES = 2                 # user messages before this turn's request carried by the brief (D52)
FILES_LOOKBACK = 3                   # earlier user messages searched for the files the request talks about
READING_CHARS = 1800                 # an analyze_image result carried by the brief (his pictures as already read)
READING_TOOLS = ("analyze_image", "look_at_image_url")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")


def image_refs(turn: Any) -> list:
    """The pictures among the files the brief carries (a sub-agent then gets analyze_image to read them)."""
    return [ref for ref in getattr(turn, "attachments", None) or [] if str(ref.path or ref.name).lower().endswith(IMAGE_SUFFIXES)]
MAX_KEPT_RUNS = 3                    # live runs kept for delegate_task(continue=...) within the turn (D55; later
                                     # turns restore them from disk: run_records.py)


@dataclass(frozen=True)
class FileRef:
    """A file attached to the turn's message: its name and where it is on disk ("" = not on disk)."""
    name: str
    path: str = ""


@dataclass
class KeptRun:
    """A finished sub-agent run that can be continued in the same turn (agent.delegation_resume)."""
    run_id: str
    agent: str
    loop: Any                        # the AgentLoop with its ephemeral transcript
    produced: int = 0                # files of the loop already returned (a continuation returns only new ones)
    max_steps: int = 0               # the run's own step budget (the user's answer to its question gets it again)
    kind: str = "specialist"


@dataclass
class DelegationTurn:
    request_text: str = ""
    attachments: list[FileRef] = field(default_factory=list)
    earlier: list[str] = field(default_factory=list)          # earlier user messages, oldest first
    readings: list[str] = field(default_factory=list)         # how CarlEgid read his pictures (analyze_image results)
    language: str = ""
    effort: str = "normal"
    intent: Callable[[], Any] | None = None                     # -> IntentContract | None
    recorder: Any = None                                        # task_store recorder of the turn (run page)
    offers: list = field(default_factory=list)                  # on_demand.Offer of the turn
    gate: Any = None                                            # agent_gate.GateRecord: tier, chosen agent, sources
    # The Agent Gate's tier for the turn ("A" certain, "B" probable, "" none / no gate): read by the delegation-step
    # thinking (engine/agents/loop/delegation_thinking.py); nothing else depends on it
    gate_tier: str = ""
    outcomes: list[dict] = field(default_factory=list)          # SpecialistOutcome.to_dict() of every delegation
    packs: list[str] = field(default_factory=list)             # instruction packs the main agent loaded (delegation/packs.py)
    skill: str = ""                                             # the skill in the main turn's prompt (delegation/skills.py)
    # A chat turn (engine/agents/loop/chat_budget.py): set by the chat runner, never for a coding or plan turn
    chat_turn: bool = False
    started: float = field(default_factory=time.monotonic)
    model_waits: Any = None                                     # its waits for a model to load (llm/residency/model_waits.py)
    must_answer: bool = False                                   # a delegation was refused: the main run closes
    search_state: Any = None                                    # search_guard.SearchState shared with the sub-agents
    _runs: "OrderedDict[str, KeptRun]" = field(default_factory=OrderedDict)
    _waiting: dict[str, KeptRun] = field(default_factory=dict)  # runs that asked the user (engine/agents/delegation/waiting.py)
    _ids: Any = field(default_factory=lambda: itertools.count(1))
    known_ids: set = field(default_factory=set)                 # ids of the chat's earlier runs (run_records.py)
    main_loop: Any = None                                       # the turn's main AgentLoop (a fork copies its request)
    outlives_turn: bool = False                                 # a background run: the turn's time budget is not its own

    # ------------------------------------------------------------------ inputs
    def contract(self) -> Any:
        """The Intent Contract of the turn as it is now (None when the turn has none or the getter fails)."""
        if self.intent is None:
            return None
        try:
            return self.intent()
        except Exception as exc:                                 # a help: never a reason to fail a delegation
            logger.debug("Intent Contract not read for the brief: %s", exc)
            return None

    def set_offers(self, offers: list) -> None:
        self.offers = list(offers or [])

    def note_pack(self, name: str) -> None:
        """A pack the main agent loaded with load_instructions: a delegated specialist gets it when relevant."""
        if name and name not in self.packs:
            self.packs.append(name)

    # ------------------------------------------------------------------ outcomes
    def new_run_id(self, agent: str) -> str:
        run_id = f"{agent}-{next(self._ids)}"
        # taken by a run of this turn, one carried over from the previous turn, or one kept from an earlier turn
        while run_id in self._runs or run_id in self._waiting or run_id in self.known_ids:
            run_id = f"{agent}-{next(self._ids)}"
        return run_id

    def record(self, outcome: dict) -> None:
        self.outcomes.append(dict(outcome))

    def delegated_agents(self) -> list[str]:
        return [str(o.get("agent")) for o in self.outcomes if o.get("agent")]

    # ------------------------------------------------------------------ resumable runs
    def keep_run(self, run: KeptRun) -> None:
        self._runs[run.run_id] = run
        self._runs.move_to_end(run.run_id)
        while len(self._runs) > MAX_KEPT_RUNS:
            self._runs.popitem(last=False)

    def kept_run(self, run_id: str) -> KeptRun | None:
        return self._runs.get(str(run_id or "").strip())

    def hold_waiting(self, run: KeptRun) -> None:
        """A run that ended with a question to the user: the delegation tool may hand it to the next turn."""
        self._waiting[run.run_id] = run

    def waiting_run(self, run_id: str) -> KeptRun | None:
        return self._waiting.get(str(run_id or "").strip())

    def close(self) -> None:
        """End of the turn: the kept runs (and their transcripts) are dropped."""
        self._runs.clear()
        self._waiting.clear()


def _text(message: dict) -> str:
    content = message.get("content")
    return content if isinstance(content, str) else str(content or "")


def from_chat(services: ConversationStorage, conversation_id: str, request_text: str, *, language: str = "", effort: str = "normal",
              intent: Callable[[], Any] | None = None, recorder: Any = None) -> DelegationTurn:
    """The DelegationTurn of a turn whose user message is already stored (the last user message of the chat)."""
    try:
        messages = chat_messages(services, conversation_id)
    except Exception as exc:
        logger.debug("Chat not read for the delegation context: %s", exc)
        messages = []
    users = [m for m in messages if m.get("role") == "user"]
    current = users[-1] if users else {}
    # The files of this request, else those of the latest earlier message that had some (without it the agents never get
    # files sent one message before, and search in vain)
    carrier = next((m for m in reversed(users[-1 - FILES_LOOKBACK:]) if m.get("attachments")), current)
    attachments = [FileRef(str(a.get("name") or ""), str(a.get("path") or ""))
                   for a in carrier.get("attachments") or [] if isinstance(a, dict) and (a.get("name") or a.get("path"))]
    earlier = [_text(m).strip() for m in users[-1 - EARLIER_MESSAGES:-1]] if len(users) > 1 else []
    # How the pictures were already read in this chat (without it an agent reads the picture again, misreads it and
    # invents the rest: the main agent's reading never reaches it)
    readings = [_text(m)[:READING_CHARS] for m in messages[-40:]
                if m.get("role") == "tool" and m.get("tool_name") in READING_TOOLS and _text(m).strip()][-2:]
    from engine.agents.delegation.run_records import run_ids

    return DelegationTurn(request_text=request_text or _text(current), attachments=attachments,
                          earlier=[text for text in earlier if text], readings=readings, language=language or "",
                          effort=effort or "normal", intent=intent, recorder=recorder,
                          known_ids=run_ids(services, conversation_id))
