"""
Sub-agents running in a turn ("● 2 agents running" under the input box, as in Claude Code).

One AgentRegistry per turn, owned by its TurnBroadcast (agents/turn_broadcast.py), like the activity tracker.
Every sub-agent of the turn registers itself while it works: the specialists of delegate_task / delegate_parallel
and the explorer (agents/specialist_runner.py), the isolated attempts of the Arena, best-of-N and tree search
(agents/arena_runner.py run_attempt), the members of a team (agents/team_mode.py) and the independent reviewer
(agents/review/reviewer.py). The main agent of the turn is never listed. A background run (delegation/background.py)
gets a registry of its own that sends no event (install_background): it outlives the turn.

On every start, state change and end the registry sends an `agents` event with the whole current list:

    agents     [{"id", "name", "kind", "task", "started_at", "state", "parent", "title", "model", "tokens", "tools"}]
               (started_at: epoch seconds; parent: the id of the sub-agent that started this one, "" = the chat;
               tokens: the tokens its model calls processed so far; tools: its tool calls so far)
    count      len(agents)
    now        epoch seconds of the engine when the event was built (the client corrects its clock with it)
    kept       the chat's agents on its agents map, finished ones included (agent_board.py, AGM-1)
    done       only when one just ended: [{same fields, "result" (cut), "error", "ended_at"}]

A new model step or tool call refreshes the list at most once every REFRESH_S (tokens and tools): the agents map
follows the details over its own stream. The last event of a list that empties is {"agents": [], "count": 0, ...}.
The events are UI-only: they never reach the model, are not stored with the turn and never reach the turn journal; a
reconnecting client receives the current list after the replay (TurnBroadcast.subscribe). Old clients ignore the
unknown fields and event type.

The full record of every sub-agent (its prompt, steps, tool calls, result) lives on the chat's agents map
(engine/agents/runs/agent_board.py, loaded with the first sub-agent of the engine's life) until the person dismisses it.

API (no-ops when no turn is running in the current context, e.g. an Arena started from its own route):

    with agent_runs.track("coder #2", "arena", task, state="starting") as run_id:   # the owner of an entry
        agent_runs.update(run_id, "running")
        ...                                     # a run() inside the block reuses this entry instead of a new one
    with agent_runs.run("researcher", "specialist", task, loop=loop, inbox=True) as run_id:     # a sub-agent loop
        report = await loop.run()
    agent_runs.settle(run_id, report, waiting=False, run="researcher-1")   # its result (and its delegation run)
    agent_runs.check_stop()                     # the agent loop's safe point: AgentStopped when it was stopped
"""

from __future__ import annotations

import contextlib
import contextvars
import itertools
import logging
import threading
import time
from typing import Any, Callable, Iterator

from engine.core.stream_events import StreamEvent

logger = logging.getLogger(__name__)

EVENT_TYPE = "agents"
TASK_CHARS = 90                     # the task in one short line
TITLE_CHARS = 48                    # the title of a card on the agents map
REFRESH_S = 1.0                     # tokens / tool counts refresh the list at most this often
EVENT_FIELDS = ("id", "name", "kind", "task", "started_at", "state", "parent", "title", "model", "tokens", "tools")
DONE_FIELDS = ("result", "error", "ended_at")
DONE_RESULT_CHARS = 200

QUEUED, STARTING, RUNNING, SCORING = "queued", "starting", "running", "scoring"
FINISHED, FAILED, STOPPED, WAITING = "finished", "failed", "stopped", "waiting"
ENDED = (FINISHED, FAILED, STOPPED, WAITING)

_current: contextvars.ContextVar["AgentRegistry | None"] = contextvars.ContextVar("carlegid_agent_runs", default=None)
# Entry owned by an enclosing track() of this context: the sub-agent loop inside it reuses it
_reserved: contextvars.ContextVar[str | None] = contextvars.ContextVar("carlegid_agent_run_reserved", default=None)
# The record of the sub-agent whose block this context is in (its children name it as their parent; its stop flag)
_active: contextvars.ContextVar[dict | None] = contextvars.ContextVar("carlegid_agent_run_active", default=None)
_ids = itertools.count(1)


class AgentStopped(Exception):
    """Raised at a sub-agent's safe point after the person stopped it from the agents map."""


def short_task(task: Any) -> str:
    """The first non-empty line of the task, collapsed and cut to TASK_CHARS."""
    for line in str(task or "").splitlines():
        text = " ".join(line.split()).lstrip("#").strip()
        if text:
            return text if len(text) <= TASK_CHARS else text[:TASK_CHARS - 1] + "…"
    return ""


def short_title(task: Any, limit: int = TITLE_CHARS) -> str:
    """A card's title: the task's first line, cut on a word boundary."""
    text = short_task(task).rstrip("…").strip("*_` ")
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(",.;:-–")
    return (cut or text[:limit - 1]) + "…"


# --------------------------------------------------------------------------- #
# Module API (the registry of the turn running in this context)
# --------------------------------------------------------------------------- #

def install(registry: "AgentRegistry | None") -> None:
    """Makes `registry` the one of the current context (TurnBroadcast: the turn task inherits it)."""
    _current.set(registry)
    _active.set(None)


def install_background(conversation_id: str, user_id: str | None) -> None:
    """A background run (it outlives the turn): its sub-agents go to the chat's agents map only, no event."""
    install(AgentRegistry(None, conversation_id=conversation_id, user_id=user_id, background=True))


def current() -> "AgentRegistry | None":
    registry = _current.get()
    return registry if registry is not None and not registry.closed else None


@contextlib.contextmanager
def track(name: str, kind: str, task: Any = "", state: str = RUNNING) -> Iterator[str | None]:
    """Registers a sub-agent for the block and yields its id (None without a turn); a run() inside reuses it."""
    registry = current()
    if registry is None:
        yield None
        return
    run_id = registry.start(name, kind, task, state)
    token = _reserved.set(run_id)
    active = _active.set(registry.record(run_id))
    ended, error = FINISHED, ""
    try:
        yield run_id
    except AgentStopped:
        ended = STOPPED
        raise
    except BaseException as exc:                    # recorded, never swallowed
        ended, error = (STOPPED, "") if _cancelled(exc) else (FAILED, f"{type(exc).__name__}: {exc}")
        raise
    finally:
        _active.reset(active)
        _reserved.reset(token)
        registry.end(run_id, ended, error)


@contextlib.contextmanager
def run(name: str, kind: str, task: Any = "", *, loop: Any = None, inbox: bool = False) -> Iterator[str | None]:
    """
    A sub-agent loop: reuses the entry of an enclosing track() (state "running"), otherwise registers its own.
    loop: its AgentLoop (model, tokens, steps and tool calls go to the agents map); inbox: its safe point reads the
    messages the person sends it from the map (take_inbox).
    """
    registry = current()
    if registry is None:
        yield None
        return
    reserved = _reserved.get()
    if reserved is not None and registry.has(reserved):
        token = _reserved.set(None)                   # a nested sub-agent gets an entry of its own
        registry.update(reserved, RUNNING)
        watch = registry.watch(reserved, loop, inbox)
        try:
            yield reserved
        finally:
            _close(watch)
            _reserved.reset(token)
        return
    with track(name, kind, task, RUNNING) as run_id:
        token = _reserved.set(None)
        watch = registry.watch(run_id, loop, inbox) if run_id else None
        try:
            yield run_id
        finally:
            _close(watch)
            _reserved.reset(token)


def update(run_id: str | None, state: str) -> None:
    registry = current()
    if registry is not None and run_id:
        registry.update(run_id, state)


def settle(run_id: str | None, result: Any = "", *, waiting: bool = False, run: str = "") -> None:
    """After its block: the sub-agent's report, whether it waits for the person's answer, its delegation run id."""
    registry = current()
    if registry is not None and run_id and registry.board is not None:
        registry.board.settle(run_id, result, waiting=waiting, run=run)


def check_stop() -> None:
    """The agent loop's safe point: a sub-agent stopped from the agents map ends here (cheap when none is)."""
    record = _active.get()
    if record is not None and record.get("stop"):
        record["stopped"] = True                    # even when its caller catches the error (an Arena attempt)
        raise AgentStopped("stopped by the person from the agents map")


def take_inbox() -> list[str]:
    """The messages the person sent this sub-agent from the agents map since its last safe point."""
    record = _active.get()
    if record is None or not record.get("inbox"):
        return []
    notes, record["inbox"] = record["inbox"], []
    return notes


def _cancelled(exc: BaseException) -> bool:
    import asyncio
    return isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt))


def _close(watch: Any) -> None:
    if watch is not None:
        try:
            watch.close()
        except Exception as exc:                        # the map must never break a run
            logger.debug("Agent watch not closed: %s", exc)


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

class AgentRegistry:
    def __init__(self, send: Callable[[StreamEvent], None] | None, clock: Callable[[], float] = time.time,
                 conversation_id: str = "", user_id: str | None = None, background: bool = False):
        self._send = send
        self._clock = clock
        self._runs: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.closed = False
        self.last_event: StreamEvent | None = None
        self.conversation_id = conversation_id
        self.user_id = user_id
        self.background = background
        self.board: Any = None                      # the chat's agents map, from the first sub-agent (agent_board.py)
        self._refreshed = 0.0

    @property
    def count(self) -> int:
        return len(self._runs)

    def has(self, run_id: str) -> bool:
        return run_id in self._runs

    def record(self, run_id: str) -> dict | None:
        return self._runs.get(run_id)

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [{name: entry.get(name) for name in EVENT_FIELDS} for entry in self._runs.values()]

    def start(self, name: str, kind: str, task: Any = "", state: str = RUNNING) -> str:
        run_id = f"a{next(_ids)}"
        parent = _active.get()
        entry = {"id": run_id, "name": str(name or kind or "agent"), "kind": str(kind or ""),
                 "task": short_task(task), "started_at": round(self._clock(), 3), "state": str(state or RUNNING),
                 "parent": parent["id"] if parent else "", "title": short_title(task) or str(name or kind or ""),
                 "model": "", "tokens": 0, "tools": 0}
        with self._lock:
            if self.closed:
                return run_id
            self._runs[run_id] = entry
        self._board_add(entry, task)
        self._emit()
        return run_id

    def update(self, run_id: str, state: str) -> None:
        with self._lock:
            entry = self._runs.get(run_id)
            if entry is None or entry["state"] == state or self.closed:
                return
            entry["state"] = str(state)
        self._changed(entry)
        self._emit()

    def end(self, run_id: str, state: str = FINISHED, error: str = "") -> None:
        with self._lock:
            entry = self._runs.pop(run_id, None)
            if entry is None:
                return
            if entry.get("stopped"):
                state = STOPPED
            entry.update(state=state, error=error[:2000], ended_at=round(self._clock(), 3))
            closed = self.closed
        self._changed(entry)
        if not closed:
            self._emit(done=[entry])

    def refresh(self, entry: dict) -> None:
        """Tokens or tool count changed: the map at once, the list at most every REFRESH_S."""
        self._changed(entry)
        now = time.monotonic()
        if now - self._refreshed >= REFRESH_S and not self.closed and entry.get("id") in self._runs:
            self._emit()

    def watch(self, run_id: str, loop: Any, inbox: bool) -> Any:
        """Follows the sub-agent's loop for the agents map (agent_board.LoopWatch); None without a loop."""
        entry = self._runs.get(run_id)
        if entry is None or self.board is None:
            return None
        if inbox:
            entry["accepts"] = True
        if loop is None:
            return None
        from engine.agents.runs.agent_board import LoopWatch
        return LoopWatch(self, entry, loop)

    def close(self) -> None:
        """End of the turn: an agent left in the list (cancelled turn) is cleared on the listeners' side."""
        if self.closed:
            return
        with self._lock:
            left = list(self._runs.values())
            self._runs.clear()
        for entry in left:
            entry.update(state=STOPPED, ended_at=round(self._clock(), 3))
            self._changed(entry)
        if left:
            self._emit()
        self.closed = True

    def event(self, done: list[dict] | None = None) -> StreamEvent:
        agents = self.snapshot()
        data: dict[str, Any] = {"agents": agents, "count": len(agents), "now": round(self._clock(), 3)}
        if self.board is not None:
            data["kept"] = self.board.count
        if done:
            data["done"] = [_done_entry(entry) for entry in done]
        return StreamEvent(EVENT_TYPE, data)

    def _board_add(self, entry: dict, task: Any) -> None:
        try:
            if self.board is None:
                from engine.agents.runs import agent_board
                self.board = agent_board.board_for(self.conversation_id, self.user_id)
            self.board.add(entry, task, background=self.background)
        except Exception as exc:                        # the map must never break a run
            logger.debug("Agents map not updated: %s", exc)

    def _changed(self, entry: dict) -> None:
        if self.board is not None:
            self.board.changed(entry)

    def _emit(self, done: list[dict] | None = None) -> None:
        if self._send is None:
            return
        self._refreshed = time.monotonic()
        event = self.event(done)
        if not done:
            self.last_event = event
        else:
            self.last_event = StreamEvent(EVENT_TYPE, {k: v for k, v in event.data.items() if k != "done"})
        try:
            self._send(event)
        except Exception as exc:                        # the indicator must never break a turn
            logger.debug("Agents event not sent: %s", exc)


def _done_entry(entry: dict) -> dict:
    data = {name: entry.get(name) for name in EVENT_FIELDS + DONE_FIELDS}
    result = str(data.get("result") or "")
    data["result"] = result if len(result) <= DONE_RESULT_CHARS else result[:DONE_RESULT_CHARS - 1] + "…"
    data["state"] = entry.get("state")
    return data
