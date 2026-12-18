"""
The agents map of a chat (AGM-1): every sub-agent the chat started, running or finished, kept until the person
dismisses it, with what the map, the detail card and the transcript show.

One AgentBoard per chat, in memory (the MAX_CHATS most recent chats; a restart forgets them, as it forgets the runs
themselves). The turn's AgentRegistry (agent_runs.py) puts every sub-agent's record here; this module is imported
with the first sub-agent of the engine's life, never at start-up.

A record is the registry's own entry (the same dict), with:

    id, parent, name, kind, title, task, state, started_at, ended_at, model, tokens, tools, background
    prompt        the task as the agent received it (cut at PROMPT_CHARS)
    steps         [{"n", "kind": "thinking", "at", "thinking", "text"}
                   | {"n", "kind": "tool", "at", "call_id", "name", "description", "input", "output", "output_chars",
                      "ok", "seconds"}]  (the newest MAX_STEPS; "steps_dropped" counts the others)
    result, error, run (the delegation run id: delegate_task continue=<run>), stop (asked), inbox (messages)

LoopWatch follows one sub-agent's AgentLoop while it runs: its model calls (the trace observer: model, tokens), and
its tool calls and results as they are emitted (the arguments the interface may show: secrets stay masked), with the
model's thinking and words of the step read from its ephemeral transcript. Nothing here reaches a model.

Listeners (the map's stream, engine/api/routes/chat/agent_map.py) get "update" for every record that changed and
"step" for the steps of the one agent they follow; the stream batches them (THROTTLE_S).
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

from engine.agents.runs import agent_runs
from engine.core.stream_events import StreamEvent

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

MAX_CHATS = 32                   # chats with a map kept at once (the least recently used is forgotten)
MAX_RECORDS = 200                # records per chat (the oldest finished ones go first)
MAX_STEPS = 300                  # steps kept per record (the newest)
BOARD_CHARS = 4_000_000          # text of all the steps of a chat; beyond it the oldest finished runs lose their steps
PROMPT_CHARS = 12_000
RESULT_CHARS = 12_000
SUMMARY_RESULT_CHARS = 280
INPUT_CHARS = 2_000
OUTPUT_CHARS = 4_000
THINKING_CHARS = 3_000
DESCRIPTION_CHARS = 80
QUEUE_LIMIT = 500                # a listener this far behind gets a fresh snapshot instead
THROTTLE_S = 0.25                # the stream sends its batches at most this often
HEARTBEAT_S = 15.0
SUMMARY_FIELDS = agent_runs.EVENT_FIELDS + ("ended_at", "background", "error")
DESCRIBING = ("description", "summary", "title", "command", "cmd", "path", "file", "file_path", "query", "url",
              "pattern", "agent", "name", "task", "question")
ENDED = agent_runs.ENDED

_BOARDS: "OrderedDict[str, AgentBoard]" = OrderedDict()
_lock = threading.Lock()


class MessageRefused(Exception):
    """The agent cannot take a message (str(exc) is the reason, for the person)."""


def board_for(conversation_id: str, user_id: str | None) -> "AgentBoard":
    """The chat's board (created on first use); a sub-agent outside any chat gets a board of its own."""
    if not conversation_id:
        return AgentBoard("", user_id)
    with _lock:
        board = _BOARDS.get(conversation_id)
        if board is None:
            board = _BOARDS[conversation_id] = AgentBoard(conversation_id, user_id)
        _BOARDS.move_to_end(conversation_id)
        while len(_BOARDS) > MAX_CHATS:
            _BOARDS.popitem(last=False)
        return board


def existing(conversation_id: str) -> "AgentBoard | None":
    return _BOARDS.get(conversation_id)


def _cut(text: Any, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def describe(name: str, arguments: Any) -> str:
    """One short line for a tool call: its description argument, or the first telling one."""
    if isinstance(arguments, dict):
        for key in DESCRIBING:
            value = arguments.get(key)
            if isinstance(value, str) and value.strip():
                return _cut(" ".join(value.split()), DESCRIPTION_CHARS)
        for value in arguments.values():
            if isinstance(value, str) and value.strip():
                return _cut(" ".join(value.split()), DESCRIPTION_CHARS)
    return name


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, indent=1, default=str)
    except (TypeError, ValueError):
        return str(value)


class _Listener:
    def __init__(self, agent_id: str):
        self.agent_id = agent_id
        self.queue: asyncio.Queue = asyncio.Queue()
        self.loop = asyncio.get_running_loop()

    def put(self, item: tuple) -> None:
        def put() -> None:
            if self.queue.qsize() >= QUEUE_LIMIT:
                while not self.queue.empty():
                    self.queue.get_nowait()
                self.queue.put_nowait(("reset",))
            else:
                self.queue.put_nowait(item)
        try:
            if _in_loop(self.loop):
                put()
            else:
                self.loop.call_soon_threadsafe(put)
        except RuntimeError:                               # its loop is gone: the stream ended
            pass


def _in_loop(loop: asyncio.AbstractEventLoop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


class AgentBoard:
    def __init__(self, conversation_id: str, user_id: str | None):
        self.conversation_id = conversation_id
        self.user_id = user_id
        self._records: "OrderedDict[str, dict]" = OrderedDict()
        self._listeners: set[_Listener] = set()
        self._chars = 0

    # -- records ------------------------------------------------------------ #

    @property
    def count(self) -> int:
        return len(self._records)

    def get(self, run_id: str) -> dict | None:
        return self._records.get(run_id)

    def add(self, entry: dict, task: Any, background: bool = False) -> None:
        entry.update(prompt=_cut(task, PROMPT_CHARS), steps=[], steps_dropped=0, result="", error="", ended_at=None,
                     background=bool(background), run="", inbox=[], accepts=False, stop=False)
        self._records[entry["id"]] = entry
        self._trim()
        self._notify(("update", entry["id"]))

    def changed(self, entry: dict) -> None:
        if entry.get("id") in self._records:
            self._notify(("update", entry["id"]))

    def settle(self, run_id: str, result: Any = "", *, waiting: bool = False, run: str = "") -> None:
        entry = self._records.get(run_id)
        if entry is None:
            return
        if str(result or "").strip():
            entry["result"] = _cut(result, RESULT_CHARS)
        if run:
            entry["run"] = str(run)
        if waiting and entry.get("state") == agent_runs.FINISHED:
            entry["state"] = agent_runs.WAITING
        self.changed(entry)

    def add_step(self, entry: dict, step: dict) -> dict:
        steps = entry["steps"]
        step["n"] = (steps[-1]["n"] + 1) if steps else entry["steps_dropped"] + 1
        steps.append(step)
        self._chars += _size(step)
        if len(steps) > MAX_STEPS:
            self._chars -= _size(steps.pop(0))
            entry["steps_dropped"] += 1
        self._budget()
        self._notify(("step", entry["id"], step["n"]))
        return step

    def step_changed(self, entry: dict, step: dict, before: int) -> None:
        self._chars += _size(step) - before
        self._notify(("step", entry["id"], step["n"]))

    def _trim(self) -> None:
        while len(self._records) > MAX_RECORDS:
            oldest = next((rid for rid, r in self._records.items() if r.get("state") in ENDED), None)
            if oldest is None:
                return
            self._forget(oldest)

    def _budget(self) -> None:
        for entry in self._records.values():
            if self._chars <= BOARD_CHARS:
                return
            if entry.get("state") in ENDED and entry["steps"]:
                self._chars -= sum(_size(step) for step in entry["steps"])
                entry["steps_dropped"] += len(entry["steps"])
                entry["steps"] = []

    def _forget(self, run_id: str) -> None:
        entry = self._records.pop(run_id, None)
        if entry is not None:
            self._chars -= sum(_size(step) for step in entry.get("steps") or [])
            self._notify(("gone", run_id))

    # -- views -------------------------------------------------------------- #

    def summary(self, entry: dict) -> dict:
        data = {name: entry.get(name) for name in SUMMARY_FIELDS}
        data["result"] = _cut(entry.get("result"), SUMMARY_RESULT_CHARS)
        data["steps"] = len(entry.get("steps") or []) + int(entry.get("steps_dropped") or 0)
        data["stopping"] = bool(entry.get("stop")) and entry.get("state") not in ENDED
        return data

    def summaries(self, visible: Callable[[dict], bool] | None = None) -> list[dict]:
        return [self.summary(entry) for entry in list(self._records.values()) if visible is None or visible(entry)]

    def detail(self, entry: dict, services: "SettingsView | None" = None) -> dict:
        data = self.summary(entry)
        how, reason = self.messaging(entry, services)
        data.update(prompt=entry.get("prompt") or "", result=entry.get("result") or "",
                    steps=[dict(step) for step in entry.get("steps") or []],
                    steps_dropped=entry.get("steps_dropped") or 0, run=entry.get("run") or "",
                    message=how, message_note=reason)
        return data

    # -- actions ------------------------------------------------------------ #

    def stop(self, run_id: str) -> list[str]:
        """Asks the agent and the agents it started to stop at their next safe point; the ids asked."""
        asked = []
        for entry in self._family(run_id):
            if entry.get("state") not in ENDED and not entry.get("stop"):
                entry["stop"] = True
                asked.append(entry["id"])
                self._notify(("update", entry["id"]))
        return asked

    def stop_all(self) -> list[str]:
        asked: list[str] = []
        for run_id in [rid for rid, entry in self._records.items() if not entry.get("parent")]:
            asked += self.stop(run_id)
        for run_id, entry in list(self._records.items()):            # an orphan whose parent was dismissed
            if entry.get("state") not in ENDED and not entry.get("stop"):
                asked += self.stop(run_id)
        return asked

    def dismiss(self, run_id: str) -> int | None:
        """Forgets a finished agent and the finished agents it started (how many); None while it still runs."""
        family = self._family(run_id)
        if not family or family[0].get("state") not in ENDED:
            return None
        ended = [entry["id"] for entry in family if entry.get("state") in ENDED]
        for gone in ended:
            self._forget(gone)
        return len(ended)

    def dismiss_ended(self) -> int:
        ended = [rid for rid, entry in self._records.items() if entry.get("state") in ENDED]
        for run_id in ended:
            self._forget(run_id)
        return len(ended)

    def _family(self, run_id: str) -> list[dict]:
        root = self._records.get(run_id)
        if root is None:
            return []
        family, frontier = [root], {run_id}
        while frontier:
            children = [e for e in self._records.values() if e.get("parent") in frontier and e not in family]
            family += children
            frontier = {e["id"] for e in children}
        return family

    def messaging(self, entry: dict, services: "SettingsView | None" = None) -> tuple[str, str]:
        """How a message reaches the agent: "inbox" (read at its next step), "answer" / "continue" (sent as the
        chat's next message: the existing delegation code continues the same run), or "" and why not."""
        from engine.core.i18n import msg

        state = entry.get("state")
        if state not in ENDED:
            if entry.get("accepts"):
                return "inbox", ""
            return "", msg("This agent reads no message while it works: wait for its result or stop it")
        if state == agent_runs.STOPPED or state == agent_runs.FAILED:
            return "", msg("This agent did not finish: CarlEgid cannot continue it")
        run = entry.get("run") or ""
        if run and state == agent_runs.WAITING and self._waiting_run() == run:
            return "answer", ""
        if run and services is not None and _resumable(services, self.conversation_id, run):
            return "continue", ""
        return "", msg("CarlEgid cannot continue this agent: only the runs kept for delegate_task continue")

    def message(self, run_id: str, text: str, services: "SettingsView | None" = None) -> dict:
        """Sends a message to the agent (MessageRefused with the reason when it cannot take one)."""
        from engine.core.i18n import msg

        entry = self._records.get(run_id)
        text = str(text or "").strip()
        if entry is None or not text:
            raise MessageRefused(msg("Nothing to send"))
        how, reason = self.messaging(entry, services)
        if how == "inbox":
            from engine.agents.delegation import inbox
            if inbox.post(self.conversation_id, run_id, text).status != inbox.QUEUED:    # no run inbox: the map's own
                entry["inbox"].append(text)
            return {"via": "inbox"}
        if how == "answer":
            return {"via": "chat", "text": text}
        if how == "continue":
            run = entry["run"]
            return {"via": "chat", "text": f"{text}\n\n(For the agent run {run} of {entry.get('name')}: continue "
                                           f"that run with delegate_task continue={run}.)"}
        raise MessageRefused(reason)

    def _waiting_run(self) -> str:
        from engine.agents.delegation import waiting
        held = waiting.peek(self.conversation_id)
        return str(getattr(getattr(held, "run", None), "run_id", "") or "")

    # -- listeners ---------------------------------------------------------- #

    def _notify(self, item: tuple) -> None:
        for listener in list(self._listeners):
            if item[0] == "step" and listener.agent_id != item[1]:
                continue
            listener.put(item)

    async def follow(self, agent_id: str, disconnected: Callable[[], Any], visible: Callable[[dict], bool] | None = None,
                     services: "SettingsView | None" = None) -> AsyncIterator[StreamEvent]:
        """The map's stream: the board, the followed agent's detail, then the batched changes until disconnected."""
        listener = _Listener(agent_id)
        self._listeners.add(listener)
        try:
            yield self._snapshot(visible)
            if agent_id and (entry := self._records.get(agent_id)) is not None:
                yield StreamEvent("agent_detail", {"agent": self.detail(entry, services)})
            while True:
                try:
                    first = await asyncio.wait_for(listener.queue.get(), HEARTBEAT_S)
                except asyncio.TimeoutError:
                    if await disconnected():
                        return
                    continue
                await asyncio.sleep(THROTTLE_S)                      # a batch: at most one every THROTTLE_S
                items = [first]
                while not listener.queue.empty():
                    items.append(listener.queue.get_nowait())
                for event in self._batch(items, visible):
                    yield event
        finally:
            self._listeners.discard(listener)

    def _snapshot(self, visible: Callable[[dict], bool] | None) -> StreamEvent:
        return StreamEvent("agent_board", {"agents": self.summaries(visible), "now": round(time.time(), 3)})

    def _batch(self, items: list[tuple], visible: Callable[[dict], bool] | None) -> list[StreamEvent]:
        if any(item[0] == "reset" for item in items):
            return [self._snapshot(visible)]
        events: list[StreamEvent] = []
        updated = list(dict.fromkeys(item[1] for item in items if item[0] == "update"))
        records = [self._records[rid] for rid in updated if rid in self._records]
        shown = [self.summary(entry) for entry in records if visible is None or visible(entry)]
        if shown:
            events.append(StreamEvent("agent_update", {"agents": shown, "now": round(time.time(), 3)}))
        for rid in dict.fromkeys(item[1] for item in items if item[0] == "gone"):
            events.append(StreamEvent("agent_gone", {"id": rid}))
        for rid, n in dict.fromkeys((item[1], item[2]) for item in items if item[0] == "step"):
            entry = self._records.get(rid)
            step = next((s for s in (entry or {}).get("steps") or [] if s["n"] == n), None)
            if step is not None:
                events.append(StreamEvent("agent_step", {"id": rid, "step": dict(step)}))
        return events


def _size(step: dict) -> int:
    return sum(len(str(step.get(key) or "")) for key in ("input", "output", "thinking", "text"))


def _resumable(services: "SettingsView", conversation_id: str, run: str) -> bool:
    from engine.agents.delegation import run_records
    from engine.agents.delegation.options import resume_enabled
    try:
        return resume_enabled(services.settings) and run_records.load(services, conversation_id, run) is not None
    except Exception as exc:                                   # an unreadable record: not resumable
        logger.debug("Run record %s not read: %s", run, exc)
        return False


# --------------------------------------------------------------------------- #
# Following one sub-agent's loop
# --------------------------------------------------------------------------- #

class LoopWatch:
    """Model, tokens, steps and tool calls of one sub-agent's AgentLoop, while its block runs."""

    def __init__(self, registry: Any, entry: dict, loop: Any):
        self.registry, self.entry, self.loop = registry, entry, loop
        self.board: AgentBoard = registry.board
        self.open = True
        self.new_step = True
        self.calls: dict[str, dict] = {}
        model = getattr(getattr(getattr(loop, "_config", None), "model", None), "name", "")
        if model:
            entry["model"] = str(model)
        trace = getattr(loop, "trace", None)
        if trace is not None:
            trace.add_observer(self)
        self.context = getattr(loop, "_ctx", None)
        self.original = getattr(self.context, "emit", None)
        if self.context is not None and self.original is not None:
            self.context.emit = self.emit
        registry.refresh(entry)

    # trace observer (engine/agents/runs/turn_trace.py)
    def on_trace_call(self, summary: dict) -> None:
        if not self.open:
            return
        used = int(summary.get("prompt_eval_count") or 0) + int(summary.get("eval_count") or 0)
        self.entry["tokens"] = int(self.entry.get("tokens") or 0) + used
        if summary.get("model"):
            self.entry["model"] = str(summary["model"])
        self.new_step = True
        self.registry.refresh(self.entry)

    def on_trace_event(self, kind: str, text: str, problem: bool, data: dict) -> None:
        return None

    async def emit(self, event: StreamEvent) -> None:
        if self.open and event.type in ("tool_call", "tool_result") and agent_runs._active.get() is self.entry:
            try:
                self._observe(event)
            except Exception as exc:                             # the map must never break a run
                logger.debug("Agent step not recorded: %s", exc)
        await self.original(event)

    def _observe(self, event: StreamEvent) -> None:
        data = event.data
        if event.type == "tool_call":
            if self.new_step:
                self._thinking()
            arguments = data.get("arguments")
            step = self.board.add_step(self.entry, {
                "kind": "tool", "at": round(time.time(), 3), "call_id": str(data.get("call_id") or ""),
                "name": str(data.get("name") or ""), "description": describe(str(data.get("name") or ""), arguments),
                "input": _cut(_as_text(arguments), INPUT_CHARS), "output": None, "output_chars": 0, "ok": None,
                "seconds": None})
            self.calls[step["call_id"]] = step
            self.entry["tools"] = int(self.entry.get("tools") or 0) + 1
            self.registry.refresh(self.entry)
            return
        step = self.calls.pop(str(data.get("call_id") or ""), None)
        if step is None:
            return
        before = _size(step)
        output = _as_text(data.get("output"))
        step.update(output=_cut(output, OUTPUT_CHARS), output_chars=len(output), ok=bool(data.get("ok", True)),
                    seconds=round(time.time() - step["at"], 2))
        self.board.step_changed(self.entry, step, before)

    def _thinking(self) -> None:
        self.new_step = False
        content, thinking = "", ""
        last = getattr(getattr(self.loop, "_transcript", None), "last_assistant", None)
        if callable(last):
            content, thinking = last()
        if (content or "").strip() or (thinking or "").strip():
            self.board.add_step(self.entry, {"kind": "thinking", "at": round(time.time(), 3),
                                             "thinking": _cut(thinking, THINKING_CHARS),
                                             "text": _cut(content, THINKING_CHARS)})

    def close(self) -> None:
        if not self.open:
            return
        self.open = False
        if self.context is not None and getattr(self.context, "emit", None) == self.emit:
            self.context.emit = self.original
        if not self.entry.get("result"):
            answer = getattr(self.loop, "_end_turn_text", "") or getattr(self.loop, "_last_answer_text", "")
            if str(answer or "").strip():
                self.entry["result"] = _cut(answer, RESULT_CHARS)
