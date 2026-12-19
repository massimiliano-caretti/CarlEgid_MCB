"""
A graph's pause decided through CarlEgid's permission path (POST /api/graphs/interrupt), and the permission dialogs
of the CarlEgid steps (recipes, tool calls) answered with the options' own callback.

The pause (engine/agents/recipes/graph_interrupt.py): the engine opens a permission dialog in the run's chat, always
asked (no full access, grant or rule approves it; nothing is remembered), and the stream ends with its decision. The
graph's approver, when it has one, answers that dialog:

    approver(request: InterruptRequest) -> Approve(edits={...}) | Reject(reason) | None   (a function or a coroutine)

  Approve   answered allow_once with content {"edits": ...}: the edits are checked against the state schema and the
            node's editable keys by the graph
  Reject    answered deny with content {"reason": ...}
  None      not answered here: the dialog stays open for anybody else who can answer it, until the engine's own limit;
            a dialog nobody answered is NO decision (the run stays paused, resumable), never a refusal

terminal_approver asks the person at the terminal that runs the script (its answers are sent as the person's, "by":
"user", like the `carlegid` command's own dialogs); any other approver answers as a script ("by": "script"), which the
audit log keeps apart. An approver that raises refuses the dialog at once (the engine is never left waiting), the
error goes on to the script and the run stays paused: that refusal is never applied as the graph's decision.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Union

INTERRUPT_ROUTE = "/api/graphs/interrupt"
ALLOW_ONCE, DENY = "allow_once", "deny"
MAX_SHOWN_STATE_CHARS = 20_000                             # the engine's limit of the state shown in the dialog


@dataclass(frozen=True)
class Approve:
    """Go on; `edits` are state changes the person made (only the node's editable keys)."""
    edits: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Reject:
    reason: str = ""


@dataclass(frozen=True)
class InterruptRequest:
    """A pause waiting for a decision: before a node runs (when="before") or after it committed (when="after")."""
    run_id: str
    graph: str
    node: str
    when: str
    question: str
    state: dict
    editable: tuple[str, ...] = ()


Decision = Union[Approve, Reject, None]
Approver = Callable[[InterruptRequest], Union[Decision, Awaitable[Decision]]]


@dataclass(frozen=True)
class Outcome:
    """The engine's decision on a pause: decision None = nobody decided (the run stays paused)."""
    decision: Decision
    by: str = ""
    answered: bool = False


def _quoted(value: str) -> str:
    return urllib.parse.quote(value, safe="")


# --------------------------------------------------------------------------- #
# The pause
# --------------------------------------------------------------------------- #

def shown_state(state: dict) -> dict:
    """The state as the dialog shows it (bounded: a long value is shortened, the whole stays under the limit)."""
    shown: dict[str, Any] = {}
    for key, value in state.items():
        text = json.dumps(value, ensure_ascii=False)
        shown[key] = value if len(text) <= 2000 else text[:2000] + "..."
    while len(json.dumps(shown, ensure_ascii=False)) > MAX_SHOWN_STATE_CHARS and shown:
        shown.popitem()
    return shown


async def ask(transport: Any, conversation_id: str, request: InterruptRequest, approver: Approver | None,
              types: dict | None = None) -> Outcome:
    """Opens the pause's dialog in CarlEgid and returns the decision (see the module docstring). types: the JSON
    Schemas of the editable keys (StateSchema.json_schemas), so CarlEgid's web card checks an edit as the graph will."""
    from carlegid_sdk.session import _events

    body = {"conversation_id": conversation_id, "graph": request.graph, "run_id": request.run_id,
            "node": request.node, "when": request.when, "question": request.question,
            "state": shown_state(request.state), "editable": list(request.editable)}
    if types:
        body["types"] = types
    outcome = Outcome(None)
    async for event in _events(transport.stream, INTERRUPT_ROUTE, body):
        kind = event.get("type")
        if kind == "permission_request" and approver is not None:
            await _answer_pause(transport, event, request, approver)
        elif kind == "graph_decision":
            outcome = _outcome(event)
        elif kind == "error":
            raise RuntimeError(str(event.get("text") or "the engine refused the pause"))
    return outcome


async def _answer_pause(transport: Any, event: dict, request: InterruptRequest, approver: Approver) -> None:
    path = f"/api/permissions/{_quoted(str(event.get('request_id') or ''))}"
    try:
        answer = approver(request)
        if inspect.isawaitable(answer):
            answer = await answer
        if answer is not None and not isinstance(answer, (Approve, Reject)):
            raise TypeError(f"an approver returns Approve, Reject or None, not {type(answer).__name__}")
    except BaseException as exc:                           # the engine is never left waiting; the run stays paused
        await asyncio.to_thread(transport.request, "POST", path,
                                {"decision": DENY, "by": "script",
                                 "content": {"reason": f"the approver failed: {type(exc).__name__}"}})
        raise
    if answer is None:
        return                                             # left to anybody else who can answer it
    if isinstance(answer, Approve):
        body = {"decision": ALLOW_ONCE, "content": {"edits": dict(answer.edits)}}
    else:
        body = {"decision": DENY, "content": {"reason": str(answer.reason)}}
    body["by"] = getattr(approver, "answers_as", "script")
    await asyncio.to_thread(transport.request, "POST", path, body)


def _outcome(event: dict) -> Outcome:
    by, content = str(event.get("by") or ""), event.get("content") if isinstance(event.get("content"), dict) else {}
    if not event.get("answered"):
        return Outcome(None, by, False)
    if event.get("allowed"):
        edits = content.get("edits") if isinstance(content.get("edits"), dict) else {}
        return Outcome(Approve(edits=dict(edits)), by, True)
    return Outcome(Reject(reason=str(content.get("reason") or "")), by, True)


# --------------------------------------------------------------------------- #
# The person at the terminal
# --------------------------------------------------------------------------- #

def terminal_approver(request: InterruptRequest) -> Decision:
    """Asks at the terminal: approve, reject or edit the editable keys (JSON values). No terminal: None."""
    if not sys.stdin or not sys.stdin.isatty():
        return None
    where = "before it runs" if request.when == "before" else "its result"
    print(f"\n[{request.graph}] step {request.node}: {where}\n{request.question}")
    print(json.dumps(shown_state(request.state), ensure_ascii=False, indent=2))
    edits: dict[str, Any] = {}
    while True:
        choice = input("Approve [a], reject [r]" + (", edit [e]" if request.editable else "") + ": ").strip().lower()
        if choice in ("a", "approve", "y", "yes"):
            return Approve(edits=edits)
        if choice in ("r", "reject", "n", "no"):
            return Reject(reason=input("Reason (optional): ").strip())
        if choice in ("e", "edit") and request.editable:
            for key in request.editable:
                text = input(f"{key} (JSON, empty = unchanged): ").strip()
                if text:
                    try:
                        edits[key] = json.loads(text)
                    except ValueError:
                        edits[key] = text                  # a plain word is a string
            print(f"Edits: {json.dumps(edits, ensure_ascii=False)}")


terminal_approver.answers_as = "user"                      # type: ignore[attr-defined]  the person typed the answer


# --------------------------------------------------------------------------- #
# The dialogs of the CarlEgid steps
# --------------------------------------------------------------------------- #

async def answer_permission(transport: Any, options: Any, event: dict, conversation_id: str | None) -> str:
    """A permission_request of a recipe or tool step, answered like a session's (permissions.py): the options'
    can_use_tool, else their fallback ("ask" leaves it to the owner in CarlEgid). Returns the decision sent."""
    from carlegid_sdk.permissions import DENY as DENIED, decide

    request_id = str(event.get("request_id") or "")
    try:
        decision = await decide(options.can_use_tool, options.fallback(), event, conversation_id)
    except BaseException:
        await asyncio.to_thread(transport.request, "POST", f"/api/permissions/{_quoted(request_id)}",
                                {"decision": DENIED, "by": "script"})
        raise
    if decision:
        await asyncio.to_thread(transport.request, "POST", f"/api/permissions/{_quoted(request_id)}",
                                {"decision": decision, "by": "script"})
    return decision
