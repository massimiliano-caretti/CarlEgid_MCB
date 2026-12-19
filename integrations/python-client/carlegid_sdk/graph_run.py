"""
Running a compiled graph (carlegid_sdk.graph): one step at a time, a checkpoint after each, resume, pauses.

A step's life, in the checkpoint (graph_store.py):
  1. before it runs: in_flight = {node, step, attempt} is saved (the step is now "started, not committed");
  2. it runs: action(state) -> an update, merged and checked against the state schema;
  3. commit, ONE atomic write: the new state, seq + 1, in_flight cleared, the next node (the route chosen), the history.
A crash before 3 leaves the step uncommitted: resume runs it again (attempt + 1, ctx.resumed True, the same
ctx.idempotency_key, so a step that talks to something outside can recognise its own earlier attempt). A crash after
3 never runs it again: resume starts from the next node. So a step runs at least once and is committed exactly once.

Pauses: interrupt_before asks before the step runs (an approval is remembered as `cleared` for that step, so a crash
between the approval and the step does not ask twice); interrupt_after asks once the step committed, and the route
out of it is chosen after the decision (the person's edits can steer it). A pause is saved as status "interrupted"
BEFORE its dialog opens: whatever happens next (no approver, nobody answered, the process stops), the run resumes
at the same pause and asks again. Approve: the edits (only the node's editable keys, checked against the schema) are
merged and the run goes on. Reject: the node's on_reject runs next, or the run ends "rejected".

A step that raises ends the run "failed" (its error kept, the step uncommitted): resume runs it again. A route that
raises or chooses an unknown target fails the run the same way, after the step's commit: resume routes again without
running the step. KeyboardInterrupt / cancellation stop the run where it is (a crash, as far as the checkpoint goes).
Statuses done and rejected are final: resume returns them as they are.
"""

from __future__ import annotations

import asyncio
import inspect
import secrets
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from carlegid_sdk.graph_approval import Approve, Approver, InterruptRequest, ask
from carlegid_sdk.graph_state import GraphStateError
from carlegid_sdk.graph_store import (DONE, FAILED, INTERRUPTED, REJECTED, RUNNING, CheckpointError, CheckpointStore,
                                      check_run_id)

if TYPE_CHECKING:
    from carlegid_sdk.graph import Graph

START, END = "__start__", "__end__"


class _GraphApprover:
    """The default of resume(approver=...): the approver the graph was compiled with (a stable repr for the API)."""

    def __repr__(self) -> str:
        return "<the graph's approver>"


_UNSET: Any = _GraphApprover()


@dataclass
class GraphRun:
    """A run as its checkpoint has it now."""
    run_id: str
    graph: str
    status: str                                            # running | interrupted | done | rejected | failed
    state: dict
    steps: int = 0                                         # the steps committed
    next: str | None = None                                # the node that runs next (END: none)
    interrupt: InterruptRequest | None = None              # the pause waiting for a decision
    error: str = ""
    conversation_id: str | None = None                     # the run's CarlEgid chat, once it has one
    history: list[dict] = field(default_factory=list)

    @property
    def finished(self) -> bool:
        return self.status in (DONE, REJECTED)


@dataclass
class NodeContext:
    """What a node may know about its step besides the state."""
    run_id: str
    graph: str
    node: str
    step: int                                              # the step number this run is at (1, 2, ...)
    attempt: int                                           # 1, or more when an earlier attempt was cut off
    options: Any = None                                    # the graph's CarlEgidOptions (None: the defaults)
    _connect: Callable[[], Any] | None = field(default=None, repr=False)
    _chat: Callable[[], Awaitable[str]] | None = field(default=None, repr=False)

    @property
    def transport(self) -> Any:
        """The engine's HTTP client (connected at the first use: a graph of plain steps never reaches the engine)."""
        if self._connect is None:
            raise RuntimeError("this context has no CarlEgid connection")
        return self._connect()

    @property
    def resumed(self) -> bool:
        """An earlier attempt of this very step started and never committed (a crash, or a failure)."""
        return self.attempt > 1

    @property
    def idempotency_key(self) -> str:
        """The same for every attempt of this step of this run (never for another step)."""
        return f"{self.run_id}:{self.step}:{self.node}"

    async def conversation(self) -> str:
        """The run's CarlEgid chat (created at its first use and kept in the checkpoint)."""
        if self._chat is None:
            raise RuntimeError("this context has no CarlEgid connection")
        return await self._chat()


# --------------------------------------------------------------------------- #
# The compiled graph
# --------------------------------------------------------------------------- #

class CompiledGraph:
    def __init__(self, graph: "Graph", store: CheckpointStore, *, options: Any = None, transport: Any = None,
                 approver: Approver | None = None, max_steps: int = 100):
        self.graph = graph
        self.store = store
        self.options = options
        self.transport = transport
        self.approver = approver
        self.max_steps = max_steps
        self._digest = graph.digest()

    # -- public -------------------------------------------------------------

    async def run(self, state: Any, *, run_id: str | None = None) -> GraphRun:
        """A new run from `state` (checked in full against the schema); CheckpointError when run_id exists."""
        run_id = check_run_id(run_id or f"{self.graph.name}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}")
        initial = self.graph.schema.initial(state)
        with self.store.lock(run_id):
            if self.store.exists(run_id):
                raise CheckpointError(f"run {run_id} exists already: resume it, or choose another run_id")
            checkpoint = {"graph": self.graph.name, "graph_digest": self._digest, "run_id": run_id, "seq": 0,
                          "status": RUNNING, "state": initial, "next": self.graph.edges[START], "in_flight": None,
                          "interrupt": None, "cleared": None, "routing": None, "conversation_id": None,
                          "history": [], "error": ""}
            self.store.save(checkpoint)
            return await self._drive(checkpoint, self.approver)

    async def resume(self, run_id: str, *, approver: Approver | None = _UNSET) -> GraphRun:
        """Goes on from the last checkpoint: a crashed or failed step runs again, a pause asks again (with `approver`,
        or the graph's); a finished run is returned as it is."""
        with self.store.lock(run_id):
            checkpoint = self._load(run_id)
            if checkpoint["status"] in (DONE, REJECTED):
                return self._public(checkpoint)
            if checkpoint["status"] == FAILED:
                checkpoint.update(status=RUNNING, error="")
            return await self._drive(checkpoint, self.approver if approver is _UNSET else approver)

    def get(self, run_id: str) -> GraphRun:
        """The run as saved (nothing runs)."""
        return self._public(self._load(run_id))

    def runs(self) -> list[dict]:
        """This graph's runs in its checkpoint folder, newest first."""
        return [row for row in self.store.runs() if row.get("graph") == self.graph.name]

    # -- the loop -----------------------------------------------------------

    def _load(self, run_id: str) -> dict:
        checkpoint = self.store.load(run_id)
        if checkpoint.get("graph") != self.graph.name:
            raise CheckpointError(f"run {run_id} belongs to graph {checkpoint.get('graph')!r}, not {self.graph.name!r}")
        if checkpoint.get("graph_digest") != self._digest:
            raise CheckpointError(f"run {run_id} was saved by another version of graph {self.graph.name} (its nodes, "
                                  "edges, pauses or state schema changed): it is not resumed; start a new run")
        try:
            self.graph.schema.validate(checkpoint["state"])
        except GraphStateError as exc:
            raise CheckpointError(f"run {run_id}: its saved state does not match the state schema ({exc})") from exc
        return checkpoint

    async def _drive(self, checkpoint: dict, approver: Approver | None) -> GraphRun:
        while checkpoint["status"] in (RUNNING, INTERRUPTED):
            if checkpoint["status"] == INTERRUPTED:
                await self._decide(checkpoint, approver)
                if checkpoint["status"] == INTERRUPTED:
                    break                                  # nobody decided: paused, resumable
                continue
            if checkpoint.get("routing"):
                self._route(checkpoint)
                self.store.save(checkpoint)
                continue
            node = checkpoint["next"]
            if node == END:
                checkpoint["status"] = DONE
                self.store.save(checkpoint)
                break
            if checkpoint["seq"] >= self.max_steps:
                checkpoint.update(status=FAILED, error=f"max_steps ({self.max_steps}) reached before {node}")
                self.store.save(checkpoint)
                break
            spec = self.graph.nodes[node]
            if spec.interrupt_before and checkpoint.get("cleared") != {"node": node, "step": checkpoint["seq"] + 1}:
                self._pause(checkpoint, spec, "before")
                continue
            await self._step(checkpoint, spec)
        return self._public(checkpoint)

    async def _step(self, checkpoint: dict, spec: Any) -> None:
        step = checkpoint["seq"] + 1
        flight = checkpoint.get("in_flight") or {}
        attempt = int(flight.get("attempt", 0)) + 1 if (flight.get("node"), flight.get("step")) == (spec.name, step) else 1
        checkpoint["in_flight"] = {"node": spec.name, "step": step, "attempt": attempt, "started_at": time.time()}
        self.store.save(checkpoint)
        context = NodeContext(checkpoint["run_id"], self.graph.name, spec.name, step, attempt, self.options,
                              self._transport, lambda: self._conversation(checkpoint))
        started = time.monotonic()
        try:
            view = self.graph.schema.view(checkpoint["state"])
            update = spec.action(view, context) if spec.takes_context else spec.action(view)
            if inspect.isawaitable(update):
                update = await update
            state = self.graph.schema.merge(checkpoint["state"], update)
        except Exception as exc:                           # the step stays uncommitted: resume runs it again
            checkpoint.update(status=FAILED, error=f"{spec.name}: {type(exc).__name__}: {exc}"[:2000])
            self.store.save(checkpoint)
            return
        changed = sorted(key for key in state if state.get(key) != checkpoint["state"].get(key))
        checkpoint.update(state=state, seq=step, in_flight=None, cleared=None, routing=spec.name)
        checkpoint["history"].append({"step": step, "node": spec.name, "attempt": attempt, "changed": changed,
                                      "seconds": round(time.monotonic() - started, 3), "at": time.time()})
        if spec.interrupt_after:
            self._pause(checkpoint, spec, "after")         # the route is chosen after the decision
        else:
            self._route(checkpoint)
            self.store.save(checkpoint)                    # the commit: state, seq, next in one atomic write

    def _route(self, checkpoint: dict) -> None:
        """next = where the committed node leads (status failed when its route fails; resume routes again)."""
        node = checkpoint["routing"]
        try:
            target = self._target(node, checkpoint["state"])
        except Exception as exc:
            checkpoint.update(status=FAILED, error=f"route after {node}: {type(exc).__name__}: {exc}"[:2000])
            return
        checkpoint.update(next=target, routing=None)

    def _target(self, node: str, state: dict) -> str:
        if node in self.graph.edges:
            return self.graph.edges[node]
        branch = self.graph.branches[node]
        key = branch.route(self.graph.schema.view(state))
        if branch.routes is not None:
            if str(key) not in branch.routes:
                raise ValueError(f"the route chose {key!r}, not one of {sorted(branch.routes)}")
            return branch.routes[str(key)]
        if key != END and key not in self.graph.nodes:
            raise ValueError(f"the route chose {key!r}, not a node")
        return key

    # -- pauses -------------------------------------------------------------

    def _pause(self, checkpoint: dict, spec: Any, when: str) -> None:
        question = spec.question or (f"Run step {spec.name}?" if when == "before" else f"Accept the result of {spec.name}?")
        checkpoint.update(status=INTERRUPTED, interrupt={"node": spec.name, "when": when, "question": question,
                                                         "editable": list(spec.editable)})
        self.store.save(checkpoint)

    async def _decide(self, checkpoint: dict, approver: Approver | None) -> None:
        """Asks the pause's dialog in CarlEgid; applies a decision, leaves the run paused without one."""
        request = self._request(checkpoint)
        if approver is None:
            return                                         # nobody here answers: paused until a resume with one
        outcome = await ask(self._transport(), await self._conversation(checkpoint), request, approver,
                            self.graph.schema.json_schemas(request.editable))
        if outcome.decision is None:
            return
        spec = self.graph.nodes[request.node]
        entry = {"decision": "approved" if isinstance(outcome.decision, Approve) else "rejected",
                 "node": request.node, "when": request.when, "by": outcome.by, "at": time.time()}
        if isinstance(outcome.decision, Approve):
            edits = outcome.decision.edits
            refused = sorted(key for key in edits if key not in spec.editable)
            try:
                if refused:
                    raise GraphStateError([f"{key}: not editable at this pause" for key in refused])
                state = self.graph.schema.merge(checkpoint["state"], edits)
            except GraphStateError as exc:                 # the approval cannot be applied: asked again at resume
                checkpoint["history"].append({**entry, "decision": "edits refused", "error": str(exc)[:500]})
                checkpoint["error"] = f"the edits of the approval were refused: {exc}"[:2000]
                self.store.save(checkpoint)
                raise
            entry["edited"] = sorted(edits)
            checkpoint.update(state=state, status=RUNNING, interrupt=None, error="")
            if request.when == "before":
                checkpoint["cleared"] = {"node": request.node, "step": checkpoint["seq"] + 1}
            else:
                self._route(checkpoint)
        else:
            entry["reason"] = outcome.decision.reason[:500]
            if spec.on_reject is not None:
                checkpoint.update(status=RUNNING, interrupt=None, next=spec.on_reject, routing=None, cleared=None,
                                  error="")
            else:
                checkpoint.update(status=REJECTED, interrupt=None, error=f"rejected at {request.node}: "
                                                                          f"{outcome.decision.reason}"[:2000])
        checkpoint["history"].append(entry)
        self.store.save(checkpoint)

    def _request(self, checkpoint: dict) -> InterruptRequest:
        pause = checkpoint["interrupt"]
        return InterruptRequest(checkpoint["run_id"], self.graph.name, pause["node"], pause["when"],
                                pause["question"], dict(checkpoint["state"]), tuple(pause.get("editable") or ()))

    # -- CarlEgid -----------------------------------------------------------

    def _transport(self) -> Any:
        if self.transport is None:
            from carlegid_sdk import compat
            from carlegid_sdk.options import CarlEgidOptions
            from carlegid_sdk.session import default_transport

            self.options = self.options or CarlEgidOptions()
            self.transport = default_transport(self.options)
            compat.check(self.transport)
        return self.transport

    async def _conversation(self, checkpoint: dict) -> str:
        """The run's chat: created once (with the options' code folder), saved in the checkpoint at once."""
        if checkpoint.get("conversation_id"):
            return checkpoint["conversation_id"]
        transport, options = self._transport(), self.options
        model = getattr(options, "model", None)
        chat = await asyncio.to_thread(transport.request, "POST", "/api/conversations",
                                       {"title": f"Graph {self.graph.name}: {checkpoint['run_id']}"[:120],
                                        "model": model, "project_id": None})
        conversation_id = str(chat["id"])
        folder = getattr(options, "cwd", None)
        if folder:
            import os
            import urllib.parse
            path = os.path.realpath(os.path.expanduser(folder))
            await asyncio.to_thread(transport.request, "PATCH",
                                    f"/api/conversations/{urllib.parse.quote(conversation_id, safe='')}",
                                    {"code_folder": path})
        checkpoint["conversation_id"] = conversation_id
        self.store.save(checkpoint)
        return conversation_id

    def _public(self, checkpoint: dict) -> GraphRun:
        pause = self._request(checkpoint) if checkpoint.get("interrupt") else None
        return GraphRun(checkpoint["run_id"], checkpoint["graph"], checkpoint["status"], dict(checkpoint["state"]),
                        checkpoint["seq"], checkpoint.get("next"), pause, checkpoint.get("error") or "",
                        checkpoint.get("conversation_id"), list(checkpoint.get("history") or []))
