"""
Messages to a sub-agent while it works (the run inbox): the reverse of the notes a background run sends the chat.

Every sub-agent run registers here while its loop works, whatever its kind (specialists, domain and custom agents,
isolated / worktree attempts and team members through run_specialist_outcome, the explorer, forks, runs continued
or restored from disk; in the background or not), keyed by its chat and its delegation run id ("coder-1"; a run with
no run id, e.g. an isolated attempt, by its agents-map id "a12"). A background run registers when it is started,
before it waits for a slot, so a message sent while it is queued is not lost. Who posts:

  - the person, from the run's card in the chat (POST /api/chat/{id}/runs/{run}/message) or the agents map;
  - the main agent, with delegate_task(continue=<run>) on a run that is still working;
  - the correction learner, when the person states or confirms a lasting rule while runs work (forward_rule).

A message waits in the run's queue and reaches the sub-agent at its NEXT step boundary (the loop's safe point, never
inside a tool call) as a user-role note "[Message from the main conversation ...] <text>": user content with the
user's authority, never a system instruction. Each message is logged with sent_at / delivered_at in the loop's
inbox_log (the run's record keeps it: run_records.py). A message that arrives after the run's last step is not lost:
the run's report names it (leftover_note). A run that already ended keeps nothing: post() says so (FINISHED: the
existing follow-up continues it; WAITING: the chat's next message is its answer, delegation/waiting.py).

Permissions: only the run's own chat reaches it; a poster that is not the owner reaches only the runs of his own user,
and a restricted poster (a network user, an untrusted channel's turn) never reaches a run started unrestricted.

In memory only. Nothing imports this module before the engine's first sub-agent run, and a chat with no run at work
pays nothing: its turns look at sys.modules first (delegation.py runs_at_work), then at one dict entry.
"""

from __future__ import annotations

import contextlib
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from engine.core.service_views import Scheduling

QUEUED, WAITING, FINISHED, UNKNOWN, REFUSED, RUNNING = "queued", "waiting", "finished", "unknown", "refused", "running"
SOURCE_USER, SOURCE_MAIN, SOURCE_RULE = "user", "main", "rule"
MESSAGE_CHARS = 4000                 # one message (the API cuts at the same length)
MAX_QUEUED = 20                      # messages waiting for one run's next step (the oldest go first)
MAX_ENDED = 256                      # runs remembered as ended (state_of), all chats
NOTES = {
    SOURCE_USER: "[Message from the main conversation: the user writes to you while you work] {text}",
    SOURCE_MAIN: "[Message from the main conversation: the main agent adds this to your task] {text}",
    SOURCE_RULE: "[Message from the main conversation: the user has just set a lasting rule; follow it from now on] "
                 "{text}",
}
LEFTOVER = ("\n\n(Messages from the main conversation that arrived after this run's last step, never read by it: "
            "{texts})")
# A forged marker inside the text cannot pass for one of ours (or for any engine note in brackets)
_FORGED = re.compile(r"\[(?=\s*(message from|system|the user's answer|follow-up|background agent))", re.IGNORECASE)


@dataclass
class Message:
    text: str
    source: str
    sent_at: float = field(default_factory=time.time)
    delivered_at: float | None = None
    channel: str = ""

    def record(self) -> dict:
        data = {"text": self.text, "source": self.source, "sent_at": round(self.sent_at, 3),
                "delivered_at": round(self.delivered_at, 3) if self.delivered_at else None}
        if self.channel:
            data["channel"] = self.channel
        return data


@dataclass
class LiveRun:
    """One run at work, as its inbox sees it."""
    conversation_id: str
    run_id: str
    agent: str
    user_id: str | None = None
    restricted: bool = False
    board_id: str = ""
    queue: list[Message] = field(default_factory=list)
    log: list[dict] = field(default_factory=list)          # the loop's inbox_log (shared list)
    closed: bool = False
    started: float = field(default_factory=time.time)

    def take(self) -> list[Message]:
        with _lock:
            taken, self.queue = self.queue, []
        now = time.time()
        for message in taken:
            message.delivered_at = now
            self.log.append(message.record())
        return taken

    def close(self) -> list[Message]:
        """The run takes no message any more: the ones never delivered (logged as such)."""
        with _lock:
            left, self.queue, self.closed = self.queue, [], True
        for message in left:
            self.log.append(message.record())
        return left


@dataclass
class Posted:
    status: str                       # QUEUED | WAITING | FINISHED | UNKNOWN | REFUSED
    run_id: str
    agent: str = ""
    reason: str = ""


@dataclass
class Mailbox:
    """What opened() yields: the run (None: nothing to key it by) and whether this block owns it."""
    run: LiveRun | None
    owner: bool = False

    def leftover_note(self) -> str:
        """The block that owns the run closes it: the messages that came too late, for its report ("" = none)."""
        if self.run is None or not self.owner:
            return ""
        left = self.run.close()
        return LEFTOVER.format(texts=" | ".join(f'"{m.text}"' for m in left)) if left else ""


_lock = threading.Lock()
_LIVE: dict[str, dict[str, LiveRun]] = {}                    # chat -> key (run id or agents-map id) -> run
_ENDED: "OrderedDict[tuple[str, str], str]" = OrderedDict()  # (chat, run id) -> agent, for state_of


# --------------------------------------------------------------------------- #
# Runs at work
# --------------------------------------------------------------------------- #

def live_runs(conversation_id: str) -> bool:
    """A run of this chat is at work (a dict lookup)."""
    return bool(_LIVE.get(conversation_id))


def active(conversation_id: str) -> list[LiveRun]:
    with _lock:
        return [run for run in _LIVE.get(conversation_id, {}).values() if not run.closed]


def find(conversation_id: str, run_id: str) -> LiveRun | None:
    """The run at work with this delegation run id or agents-map id."""
    run_id = str(run_id or "").strip()
    with _lock:
        runs = _LIVE.get(conversation_id, {})
        found = runs.get(run_id) or next((run for run in runs.values() if run.board_id == run_id), None)
    return found if found is not None and not found.closed else None


@contextlib.contextmanager
def opened(context: Any, run_id: str | None, agent: str, loop: Any = None, *, board_id: str | None = "") -> Iterator[Mailbox]:
    """
    The run takes messages while the block runs. A run already registered under the same key (a background run,
    registered when it started) is reused: its owner closes it. loop: its AgentLoop (deliver() reads loop.inbox, the
    log goes to loop.inbox_log).
    """
    conversation_id = str(getattr(context, "conversation_id", "") or "")
    key = str(run_id or board_id or "")
    if not conversation_id or not key:
        yield Mailbox(None)
        return
    with _lock:
        run = _LIVE.get(conversation_id, {}).get(key)
        owner = run is None or run.closed
        if owner:
            run = LiveRun(conversation_id, key, str(agent or ""), getattr(context, "user_id", None),
                          bool(getattr(context, "restricted", False)))
            _LIVE.setdefault(conversation_id, {})[key] = run
    if board_id and not run.board_id:
        run.board_id = str(board_id)
    if loop is not None:
        earlier = getattr(loop, "inbox_log", None)             # a continued or restored run: its log goes on
        if isinstance(earlier, list) and earlier is not run.log:
            run.log[:0] = earlier
        loop.inbox_log = run.log
        loop.inbox = run
    try:
        yield Mailbox(run, owner)
    finally:
        if loop is not None and getattr(loop, "inbox", None) is run:
            loop.inbox = None
        if owner:
            _forget(run)


def register(context: Any, run_id: str, agent: str) -> LiveRun | None:
    """A background run, from the moment it is started (it may queue for a slot first); release() ends it."""
    conversation_id = str(getattr(context, "conversation_id", "") or "")
    if not conversation_id or not run_id:
        return None
    run = LiveRun(conversation_id, str(run_id), str(agent or ""), getattr(context, "user_id", None),
                  bool(getattr(context, "restricted", False)))
    with _lock:
        _LIVE.setdefault(conversation_id, {})[run.run_id] = run
    return run


def release(run: LiveRun | None) -> str:
    """The background run ended: closed and forgotten; the note of the messages it never read ("" = none)."""
    if run is None:
        return ""
    note = Mailbox(run, True).leftover_note()
    _forget(run)
    return note


def _forget(run: LiveRun) -> None:
    run.close()
    with _lock:
        runs = _LIVE.get(run.conversation_id, {})
        if runs.get(run.run_id) is run:
            runs.pop(run.run_id, None)
        if not runs:
            _LIVE.pop(run.conversation_id, None)
        _ENDED[(run.conversation_id, run.run_id)] = run.agent
        _ENDED.move_to_end((run.conversation_id, run.run_id))
        while len(_ENDED) > MAX_ENDED:
            _ENDED.popitem(last=False)


# --------------------------------------------------------------------------- #
# Posting and delivering
# --------------------------------------------------------------------------- #

def clean(text: str) -> str:
    """The message as the sub-agent reads it: one block of text, no control characters, no forged engine marker."""
    text = "".join(ch for ch in str(text or "") if ch in "\n\t" or ch >= " ").strip()
    return _FORGED.sub("(", text)[:MESSAGE_CHARS]


def refusal(run: LiveRun, user_id: str | None, owner: bool, restricted: bool) -> str:
    """Why this poster cannot reach the run ("" = it can)."""
    if owner:
        return ""
    if run.user_id != user_id:
        return "this agent works for another user"
    if restricted and not run.restricted:
        return "a restricted message cannot reach an agent started with full access"
    return ""


def post(conversation_id: str, run_id: str, text: str, *, source: str = SOURCE_USER, user_id: str | None = None,
         owner: bool = True, restricted: bool = False, channel: str = "", services: Scheduling | None = None) -> Posted:
    """
    Queues a message for the run's next step. owner / user_id / restricted: who sends it (the default: an engine
    caller that already checked, e.g. the agents map's route). services: to tell a finished run from an unknown one.
    """
    text = clean(text)
    run = find(conversation_id, run_id)
    if run is None:
        state, agent = state_of(services, conversation_id, run_id)
        return Posted(state if state in (WAITING, FINISHED) else UNKNOWN, run_id, agent)
    why = refusal(run, user_id, owner, restricted)
    if why:
        return Posted(REFUSED, run.run_id, run.agent, why)
    if not text:
        return Posted(REFUSED, run.run_id, run.agent, "empty message")
    with _lock:
        if run.closed:
            return Posted(FINISHED, run.run_id, run.agent)
        run.queue.append(Message(text, source if source in NOTES else SOURCE_USER, channel=str(channel or "")))
        del run.queue[:-MAX_QUEUED]
    return Posted(QUEUED, run.run_id, run.agent)


def note_of(message: Message) -> str:
    note = NOTES.get(message.source, NOTES[SOURCE_USER]).format(text=message.text)
    return note + (f" (sent from {message.channel})" if message.channel else "")


def deliver(loop: Any, transcript: Any) -> bool:
    """The loop's safe point: the queued messages join the run's transcript as marked user notes. True: some did."""
    run = getattr(loop, "inbox", None)
    if run is None or not run.queue:
        return False
    taken = run.take()
    add = getattr(transcript, "add_inbox_note", None)
    for message in taken:
        if add is not None:
            add(note_of(message))
        else:                                                   # a transcript of another kind: still delivered
            transcript.add_user_note(note_of(message))
    return bool(taken)


def forward_rule(conversation_id: str, user_id: str | None, rule: str) -> int:
    """A lasting rule the person set during this chat reaches its runs at work (his own); how many."""
    rule = str(rule or "").strip()
    if not rule or not live_runs(conversation_id):
        return 0
    sent = 0
    for run in active(conversation_id):
        if run.user_id == user_id and post(conversation_id, run.run_id, rule, source=SOURCE_RULE).status == QUEUED:
            sent += 1
    return sent


# --------------------------------------------------------------------------- #
# A run that is not at work
# --------------------------------------------------------------------------- #

def state_of(services: Scheduling | None, conversation_id: str, run_id: str) -> tuple[str, str]:
    """(RUNNING | WAITING | FINISHED | UNKNOWN, agent) of a run of the chat."""
    run_id = str(run_id or "").strip()
    run = find(conversation_id, run_id)
    if run is not None:
        return RUNNING, run.agent
    from engine.agents.delegation import waiting

    held = waiting.peek(conversation_id)
    if held is not None and held.run.run_id == run_id:
        return WAITING, held.run.agent
    with _lock:
        ended = _ENDED.get((conversation_id, run_id))
    if ended is not None:
        return FINISHED, ended
    if services is not None:
        record = _record(services, conversation_id, run_id)
        if record is not None:
            return FINISHED, record.agent
        registry = getattr(services, "background_tasks", None)
        try:
            tasks = registry.tasks(conversation_id) if registry is not None else []
        except Exception:
            tasks = []
        for task in tasks:
            if getattr(task, "command", "") == run_id and getattr(task, "kind", "") == "agent":
                return FINISHED, str(getattr(task, "label", "")).split(":", 1)[0]
    return UNKNOWN, ""


def _record(services: Scheduling, conversation_id: str, run_id: str) -> Any:
    from engine.agents.delegation import run_records
    try:
        return run_records.load(services, conversation_id, run_id)
    except Exception:
        return None


def resumable(services: Scheduling | None, conversation_id: str, run_id: str) -> bool:
    """The existing follow-up can continue it (agent.delegation_resume and its record on disk)."""
    from engine.agents.delegation.options import resume_enabled
    settings = getattr(services, "settings", None)
    return settings is not None and resume_enabled(settings) and _record(services, conversation_id, run_id) is not None


def chat_text(services: Scheduling | None, conversation_id: str, run_id: str, agent: str, state: str, text: str) -> str:
    """The message as the chat's next message, for a run that no longer works: the answer to its question (WAITING),
    the existing follow-up (FINISHED and resumable), or the message with what it is about."""
    if state == WAITING:
        return text
    if resumable(services, conversation_id, run_id):
        return (f"{text}\n\n(For the agent run {run_id} of {agent}: continue that run with delegate_task "
                f"continue={run_id}.)")
    return f"{text}\n\n(About the agent run {run_id} of {agent}, which has already finished.)"


def card(conversation_id: str, run: LiveRun, label: str = "") -> dict:
    """The run's card in the chat (interface/js/components/agent_run_card.js)."""
    from engine.core.ids import new_id
    return {"id": new_id(), "kind": "agent_run", "name": "agent run", "conversation_id": conversation_id,
            "run": run.run_id, "agent": run.agent, "label": str(label or run.agent)[:120]}


async def show_card(context: Any, mailbox: Mailbox) -> None:
    """A run of the main agent in a turn the person watches: its card in the chat while it works (live only: once it
    ended, the agents map has it). A background run's card comes with delegate_task's result instead."""
    if (mailbox.run is None or not mailbox.owner or getattr(context, "delegation_depth", 0)
            or not getattr(context, "interactive", False) or getattr(context, "unattended", False)):
        return
    from engine.core import stream_events
    try:
        await context.emit(stream_events.attachment(card(context.conversation_id, mailbox.run)))
    except Exception:                                            # a help: never a reason to fail the run
        pass


def clear() -> None:
    """Tests: no run anywhere."""
    with _lock:
        _LIVE.clear()
        _ENDED.clear()
