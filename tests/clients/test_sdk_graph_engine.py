"""
carlegid_sdk.graph (PC-6.2) with the engine: the pauses decided through CarlEgid's permission path and the CarlEgid
steps (turn, recipe, tool).

The pauses run against EngineBridge: the engine's own route body (GraphInterruptBody), graph_interrupt.decide and a
real PermissionManager on an event loop of their own, reached through the SDK's Transport (request / stream) as over
HTTP. Covered: approve with edits (by "script" or the person's "user"), reject (ends "rejected", or on_reject's node),
a pause nobody answers stays paused and resumes later (never a refusal), a pause with no approver, edits outside the
editable keys or of the wrong type refused (the run stays paused), interrupt_after routes on the edited state and
never runs the step again, an approval survives a failure of its step (no second question), full access never
answers a pause, an approver that raises refuses at once and leaves the run paused, the audit rows.
"""

from __future__ import annotations

import asyncio
import json
import queue
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import TypedDict

import pytest

import tests.support.in_memory_engine  # noqa: F401  (puts integrations/python-client on sys.path)
from carlegid_sdk import CarlEgidOptions
from carlegid_sdk.graph import (END, START, Approve, Graph, GraphStateError, InterruptRequest, NodeError, Reject,
                                recipe_step, tool_step, turn_step)
from engine.agents.recipes import graph_interrupt
from engine.api.routes.integrations.agents import GraphInterruptBody
from engine.security.permissions import permission_manager
from engine.security.permissions.permission_manager import PermissionManager
from tests.support.in_memory_engine import InMemoryEngine


class Audit:
    def __init__(self):
        self.rows: list[dict] = []

    def record(self, tool_name, arguments, outcome, summary, conversation_id, user_id, agent=None, decided_by=None):
        self.rows.append({"tool": tool_name, "arguments": arguments, "outcome": outcome, "agent": agent,
                          "decided_by": decided_by, "conversation_id": conversation_id})


class EngineBridge:
    """The engine side of /api/graphs/interrupt and /api/permissions/{id}, behind the SDK's Transport."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.services = SimpleNamespace(permissions=PermissionManager({}), audit=Audit())
        self.requests: list[tuple[str, str, dict]] = []
        self.dialogs: list[dict] = []
        self.bodies: list[dict] = []                       # what the SDK posted to /api/graphs/interrupt

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)

    def request(self, method, path, body=None):
        self.requests.append((method, path, body))
        if method == "POST" and path == "/api/conversations":
            return {"id": "chat-1"}
        if method == "POST" and path.startswith("/api/permissions/"):
            request_id = path.rsplit("/", 1)[1]
            resolve = self.services.permissions.resolve
            done = asyncio.run_coroutine_threadsafe(
                asyncio.to_thread(resolve, request_id, body["decision"], body.get("by", "user"), body.get("content")),
                self.loop).result(timeout=5)
            return {"ok": done}
        return {}

    def stream(self, path, body):
        assert path == "/api/graphs/interrupt"
        checked = GraphInterruptBody(**body)               # the route's own validation of the request
        self.bodies.append(body)
        arguments = graph_interrupt.dialog_arguments(checked.graph, checked.run_id, checked.node, checked.when,
                                                     checked.question, checked.state, checked.editable)
        events: queue.Queue = queue.Queue()

        async def emit(event):
            if event.type == "permission_request":
                self.dialogs.append(event.data)
            events.put({"type": event.type, **event.data})

        async def decide():
            try:
                result = await graph_interrupt.decide(self.services, checked.conversation_id, None, arguments, emit)
                events.put({"type": result.type, **result.data})
            finally:
                events.put(None)

        asyncio.run_coroutine_threadsafe(decide(), self.loop)
        while (event := events.get(timeout=30)) is not None:
            yield json.loads(json.dumps(event))
        yield {"type": "done"}


@pytest.fixture()
def engine():
    bridge = EngineBridge()
    yield bridge
    bridge.close()


class Draft(TypedDict, total=False):
    topic: str
    plan: str
    applied: list[str]
    reviewed: bool


def draft_graph(applied: list | None = None, **pause) -> Graph:
    applied = applied if applied is not None else []
    graph = Graph("draft", state=Draft)
    graph.add_node("plan", lambda s: {"plan": f"plan for {s['topic']}"})
    graph.add_node("apply", lambda s: applied.append(s["plan"]) or {"applied": [s["plan"]]},
                   **({"interrupt_before": True, "editable": ["plan"], "question": "Apply it?"} | pause))
    graph.add_edge(START, "plan").add_edge("plan", "apply").add_edge("apply", END)
    if pause.get("on_reject"):
        graph.add_node("replan", lambda s: {"plan": "a safer plan"}).add_edge("replan", "apply")
    return graph


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# Pauses
# --------------------------------------------------------------------------- #

def test_approve_with_edits_goes_on_with_the_edited_state(engine, tmp_path):
    asked: list[InterruptRequest] = []

    def approver(request):
        asked.append(request)
        return Approve(edits={"plan": "the owner's plan"})

    applied: list = []
    app = draft_graph(applied).compile(checkpoints=tmp_path, transport=engine, approver=approver)
    result = run(app.run({"topic": "dates"}, run_id="a"))
    assert result.status == "done" and applied == ["the owner's plan"]
    assert asked[0].node == "apply" and asked[0].when == "before" and asked[0].editable == ("plan",)
    assert asked[0].state["plan"] == "plan for dates" and asked[0].question == "Apply it?"
    dialog = engine.dialogs[0]
    assert dialog["tool"] == "graph_interrupt" and dialog["arguments"]["state"]["plan"] == "plan for dates"
    assert "approve step apply before it runs" in dialog["summary"]
    assert engine.services.audit.rows == [{"tool": "graph_interrupt", "outcome": "ok", "agent": "graph",
                                           "decided_by": "script", "conversation_id": "chat-1",
                                           "arguments": {"graph": "draft", "run_id": "a", "node": "apply",
                                                         "when": "before", "question": "Apply it?",
                                                         "editable": ["plan"]}}]
    decision = [entry for entry in result.history if "decision" in entry][0]
    assert decision["decision"] == "approved" and decision["by"] == "script" and decision["edited"] == ["plan"]
    assert result.conversation_id == "chat-1"


def test_the_pause_sends_the_json_schemas_of_its_editable_keys(engine, tmp_path):
    """The web card checks an edit with them (interface/js/components/graph_pause_schema.js), as the graph will."""
    app = draft_graph(editable=["plan", "applied"]).compile(checkpoints=tmp_path, transport=engine,
                                                            approver=lambda request: Approve())
    assert run(app.run({"topic": "dates"}, run_id="t")).status == "done"
    assert engine.bodies[0]["types"] == {"plan": {"type": "string"},
                                         "applied": {"type": "array", "items": {"type": "string"}}}
    assert GraphInterruptBody(**engine.bodies[0]).types == engine.bodies[0]["types"]


def test_the_person_at_the_terminal_answers_as_the_user(engine, tmp_path):
    def person(request):
        return Approve()

    person.answers_as = "user"
    run(draft_graph().compile(checkpoints=tmp_path, transport=engine, approver=person).run({"topic": "x"}, run_id="u"))
    assert engine.services.audit.rows[0]["decided_by"] == "user"
    sent = [body for method, path, body in engine.requests if path.startswith("/api/permissions/")]
    assert sent == [{"decision": "allow_once", "content": {"edits": {}}, "by": "user"}]


def test_reject_ends_the_run_or_takes_the_on_reject_node(engine, tmp_path):
    applied: list = []
    app = draft_graph(applied).compile(checkpoints=tmp_path, transport=engine,
                                       approver=lambda request: Reject("too risky"))
    rejected = run(app.run({"topic": "x"}, run_id="r"))
    assert rejected.status == "rejected" and rejected.finished and applied == []
    assert rejected.error == "rejected at apply: too risky" and engine.services.audit.rows[-1]["outcome"] == "denied"
    assert run(app.resume("r")).status == "rejected"      # final: nothing asked again
    assert len(engine.dialogs) == 1

    answers = iter([Reject("no"), Approve()])
    app = draft_graph(applied, on_reject="replan").compile(checkpoints=tmp_path, transport=engine,
                                                           approver=lambda request: next(answers))
    result = run(app.run({"topic": "x"}, run_id="rr"))
    assert result.status == "done" and applied == ["a safer plan"]
    assert [e.get("node") for e in result.history] == ["plan", "apply", "replan", "apply", "apply"]


def test_a_pause_nobody_answers_stays_paused_and_resumes_later(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 0.2)
    applied: list = []
    app = draft_graph(applied).compile(checkpoints=tmp_path, transport=engine, approver=lambda request: None)
    paused = run(app.run({"topic": "x"}, run_id="p"))
    assert paused.status == "interrupted" and paused.interrupt.node == "apply" and applied == []
    assert engine.services.audit.rows[-1]["decided_by"] == "expired"          # recorded, and NOT a refusal
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 30)       # this one is answered, on a slow PC too
    again = run(app.resume("p", approver=lambda request: Approve()))
    assert again.status == "done" and applied == ["plan for x"] and len(engine.dialogs) == 2


def test_without_an_approver_the_run_stops_paused_without_asking(engine, tmp_path):
    applied: list = []
    app = draft_graph(applied).compile(checkpoints=tmp_path, transport=engine)
    paused = run(app.run({"topic": "x"}, run_id="n"))
    assert paused.status == "interrupted" and paused.steps == 1 and engine.dialogs == [] and engine.requests == []
    assert app.get("n").interrupt.question == "Apply it?"
    assert run(app.resume("n")).status == "interrupted"                    # still nobody to answer
    done = run(app.resume("n", approver=lambda request: Approve(edits={"plan": "later"})))
    assert done.status == "done" and applied == ["later"]


def test_edits_outside_the_editable_keys_or_of_the_wrong_type_are_refused(engine, tmp_path):
    app = draft_graph().compile(checkpoints=tmp_path, transport=engine,
                                approver=lambda request: Approve(edits={"topic": "sneaky"}))
    with pytest.raises(GraphStateError, match="topic: not editable at this pause"):
        run(app.run({"topic": "x"}, run_id="e"))
    saved = app.get("e")
    assert saved.status == "interrupted" and saved.state["topic"] == "x" and "edits" in saved.error
    with pytest.raises(GraphStateError, match="plan: expected str, got int"):
        run(app.resume("e", approver=lambda request: Approve(edits={"plan": 7})))
    done = run(app.resume("e", approver=lambda request: Approve(edits={"plan": "fine"})))
    assert done.status == "done" and done.state["applied"] == ["fine"]


def test_interrupt_after_routes_on_the_edited_state_and_never_reruns_the_step(engine, tmp_path):
    runs: list = []
    graph = Graph("review", state=Draft)
    graph.add_node("write", lambda s: runs.append("write") or {"plan": "draft 1", "reviewed": False},
                   interrupt_after=True, editable=["reviewed"])
    graph.add_node("publish", lambda s: {"applied": [s["plan"]]})
    graph.add_edge(START, "write").add_edge("publish", END)
    graph.add_conditional_edges("write", lambda s: "ok" if s["reviewed"] else "stop", {"ok": "publish", "stop": END})
    app = graph.compile(checkpoints=tmp_path, transport=engine, approver=lambda request: Approve({"reviewed": True}))
    result = run(app.run({}, run_id="after"))
    assert result.status == "done" and result.state["applied"] == ["draft 1"] and runs == ["write"]
    assert engine.dialogs[0]["arguments"]["when"] == "after"
    assert "review the result of step write" in engine.dialogs[0]["summary"]


def test_an_approval_is_not_asked_again_when_its_step_fails(engine, tmp_path):
    asked, attempts = [], []

    def apply(state, ctx):
        attempts.append(ctx.attempt)
        if ctx.attempt == 1:
            raise RuntimeError("network down")
        return {"applied": [state["plan"]]}

    graph = Graph("once", state=Draft).add_node("plan", lambda s: {"plan": "p"})
    graph.add_node("apply", apply, interrupt_before=True).add_edge(START, "plan").add_edge("plan", "apply")
    app = graph.add_edge("apply", END).compile(checkpoints=tmp_path, transport=engine,
                                               approver=lambda request: asked.append(1) or Approve())
    assert run(app.run({}, run_id="o")).status == "failed"
    assert run(app.resume("o")).status == "done" and asked == [1] and attempts == [1, 2]


def test_full_access_in_the_chat_never_answers_a_pause(engine, tmp_path):
    engine.services.permissions.set_full_access("chat-1", True)
    asked: list = []
    app = draft_graph().compile(checkpoints=tmp_path, transport=engine,
                                approver=lambda request: asked.append(request.node) or Approve())
    assert run(app.run({"topic": "x"}, run_id="f")).status == "done" and asked == ["apply"]
    assert engine.services.audit.rows[0]["decided_by"] == "script"           # the dialog was shown and answered


def test_an_approver_that_raises_refuses_at_once_and_leaves_the_run_paused(engine, tmp_path):
    def broken(request):
        raise ValueError("widget crashed")

    app = draft_graph().compile(checkpoints=tmp_path, transport=engine, approver=broken)
    with pytest.raises(ValueError, match="widget crashed"):
        run(app.run({"topic": "x"}, run_id="b"))
    assert app.get("b").status == "interrupted"
    sent = [body for method, path, body in engine.requests if path.startswith("/api/permissions/")]
    assert sent[0]["decision"] == "deny" and sent[0]["content"] == {"reason": "the approver failed: ValueError"}


def test_the_route_refuses_a_bad_request():
    with pytest.raises(ValueError):
        GraphInterruptBody(conversation_id="c", graph="g", run_id="r", node="n", when="later")
    with pytest.raises(ValueError):
        GraphInterruptBody(conversation_id="c", graph="", run_id="r", node="n")


# --------------------------------------------------------------------------- #
# The CarlEgid steps
# --------------------------------------------------------------------------- #

class StepsEngine(InMemoryEngine):
    """The routes of the CarlEgid steps: a chat turn (InMemoryEngine), a recipe run, a tool call."""

    recipe_events: list[dict] = []
    tool_events: list[dict] = []

    def stream(self, path, body):
        if path in ("/api/recipes/run", "/api/mcp-serve/call"):
            self.requests.append(("STREAM", path, body))
            yield from (self.recipe_events if path == "/api/recipes/run" else self.tool_events)
            yield {"type": "done"}
            return
        yield from self.stream_chat(body, path)


class Work(TypedDict, total=False):
    task: str
    answer: str
    result: dict
    found: dict


def test_turn_recipe_and_tool_steps_through_the_engine_routes(tmp_path):
    engine = StepsEngine()
    engine.recipe_events = [
        {"type": "permission_request", "request_id": "q1", "tool": "run_shell", "summary": "Run pytest"},
        {"type": "message_end", "message": {"id": "m2", "content": "Fixed the parser."}},
        {"type": "recipe_result", "title": "Fix", "conversation_id": "c-recipe", "attempts": 2, "outcome": "passed",
         "checks": [{"command": "pytest -q", "status": "passed", "exit_code": 0, "output": "ok"}]}]
    engine.tool_events = [{"type": "tool_result", "name": "search_code", "ok": True, "output": "parser.py:12",
                           "files": [], "error_kind": ""}]
    graph = Graph("work", state=Work)
    graph.add_node("ask", turn_step("Where is {task}?", into="answer"))
    graph.add_node("fix", recipe_step("title: Fix\nprompt: Fix {{ area }}\n", into="result",
                                      params=lambda s: {"area": s["task"]}))
    graph.add_node("find", tool_step("search_code", {"query": "{task}"}, into="found"))
    graph.add_edge(START, "ask").add_edge("ask", "fix").add_edge("fix", "find").add_edge("find", END)
    options = CarlEgidOptions(permission_fallback="deny")
    result = run(graph.compile(checkpoints=tmp_path, transport=engine, options=options).run({"task": "the parser"},
                                                                                             run_id="w"))
    assert result.status == "done", result.error
    assert result.state["answer"] == "The answer is 42."
    assert result.state["result"] == {"outcome": "passed", "conversation_id": "c-recipe", "attempts": 2,
                                      "answer": "Fixed the parser.",
                                      "checks": [{"command": "pytest -q", "status": "passed", "exit_code": 0}]}
    assert result.state["found"] == {"ok": True, "output": "parser.py:12"}
    assert engine.chats[0]["message"] == "Where is the parser?" and engine.chats[0]["conversation_id"] == "c-1"
    streams = {path: body for method, path, body in engine.requests if method == "STREAM"}
    assert streams["/api/recipes/run"]["params"] == {"area": "the parser"}
    assert streams["/api/recipes/run"]["conversation_id"] is None
    assert streams["/api/mcp-serve/call"] == {"conversation_id": "c-1", "name": "search_code",
                                              "arguments": {"query": "the parser"}, "call_id": "w:3:find"}
    assert engine.decisions() == {"q1": "deny"}            # the options' fallback, never an approval by the graph
    assert [path for method, path, _ in engine.requests if method == "POST" and path == "/api/conversations"] == \
        ["/api/conversations"]                             # one chat for the whole run


def test_a_carlegid_step_without_its_result_fails_and_runs_again(tmp_path):
    engine = StepsEngine()
    engine.tool_events = [{"type": "error", "text": "Tool not offered: write_file"}]
    graph = Graph("tool", state=Work).add_node("find", tool_step("write_file", {"path": "a"}, into="found"))
    app = graph.add_edge(START, "find").add_edge("find", END).compile(checkpoints=tmp_path, transport=engine)
    failed = run(app.run({}, run_id="t"))
    assert failed.status == "failed" and "NodeError" in failed.error and "Tool not offered" in failed.error
    engine.tool_events = [{"type": "tool_result", "name": "write_file", "ok": False, "output": "ERROR: DENIED",
                           "error_kind": "denied"}]
    done = run(app.resume("t"))
    assert done.status == "done" and done.state["found"] == {"ok": False, "output": "ERROR: DENIED",
                                                             "error_kind": "denied"}
    from carlegid_sdk.graph_nodes import _values, render

    with pytest.raises(NodeError, match="names {missing}"):
        render("{missing}", {})
    assert _values({"q": "find {task}"}, {"task": "x"}) == {"q": "find x"}
    assert _values(lambda s: {"code": "def f(): return {1: 2}"}, {}) == {"code": "def f(): return {1: 2}"}


# --------------------------------------------------------------------------- #
# The example of docs/GRAPH_API.md, as written
# --------------------------------------------------------------------------- #

class DocEngine(StepsEngine):
    """The chat and recipe routes in memory, the pause's routes through the real permission path (EngineBridge)."""

    def __init__(self, bridge: EngineBridge, outcomes: list[str]):
        super().__init__()
        self.bridge, self.outcomes = bridge, list(outcomes)

    def request(self, method, path, body=None):
        if method == "POST" and path.startswith("/api/permissions/") and path.rsplit("/", 1)[1] in \
                {dialog["request_id"] for dialog in self.bridge.dialogs}:
            self.requests.append((method, path, body))
            return self.bridge.request(method, path, body)
        return super().request(method, path, body)

    def stream(self, path, body):
        if path == "/api/graphs/interrupt":
            yield from self.bridge.stream(path, body)
            return
        if path == "/api/recipes/run":
            self.requests.append(("STREAM", path, body))
            yield {"type": "recipe_result", "title": "Apply a reviewed plan", "conversation_id": "c-recipe",
                   "attempts": 2, "outcome": self.outcomes.pop(0), "checks": []}
            yield {"type": "done"}
            return
        yield from self.stream_chat(body, path)


def page_example() -> dict:
    page = (Path(__file__).resolve().parents[2] / "docs" / "GRAPH_API.md").read_text(encoding="utf-8")
    code = page.split("```python\n", 1)[1].split("```", 1)[0]
    namespace: dict = {"__name__": "fix_with_review"}
    exec(compile(code, "GRAPH_API.md", "exec"), namespace)                # noqa: S102 (the page's own example)
    return namespace


def test_the_pages_example_runs_as_written(engine, tmp_path, capsys):
    example = page_example()
    project = tmp_path / "project"
    project.mkdir()
    fake = DocEngine(engine, ["failed", "passed"])
    plans: list[str] = []

    def owner(request):
        plans.append(request.state["plan"])
        return Approve(edits={"plan": f"reviewed: {request.state['plan']}"})

    argv = [str(project), "the date parser rejects 2026-02-29", "--run-id", "fix-dates",
            "--checkpoints", str(tmp_path / "runs")]
    assert run(example["main"](argv, transport=fake, approver=owner)) == 0
    printed = capsys.readouterr().out
    assert "fix-dates: done after 6 steps" in printed and "tests: passed; chat: c-recipe" in printed
    assert plans == ["The answer is 42.", "The answer is 42."]              # asked before each apply
    recipes = [body for method, path, body in fake.requests if method == "STREAM"]
    assert [body["params"] for body in recipes] == [{"plan": "reviewed: The answer is 42."}] * 2
    assert recipes[0]["project_folder"] == str(project.resolve())
    assert fake.chats[0]["message"].startswith("In this project: the date parser rejects 2026-02-29.")
    assert len(engine.services.audit.rows) == 2
    assert run(example["main"](argv, transport=fake, approver=owner)) == 0  # the same run: finished, nothing runs
    assert len(fake.chats) == 2 and len(engine.dialogs) == 2
