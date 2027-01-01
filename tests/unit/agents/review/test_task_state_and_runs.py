"""
Durable task state, Run page, delivery report and re-check of reviewer findings.

  engine/agents/runs/task_store/            transactional state per step, crash resume, handoff
  engine/api/routes/chat/runs.py              Run page data (new and old turns), reproduce, per-chat trace mode
  engine/agents/review/delivery.py       engineer-style delivery report (no claims without evidence)
  engine/agents/review/finding_check.py  verification of the reviewer's findings

A "crash" is a turn left blocked in the middle and a NEW services instance on the same database file.
The multi-turn test runs two turns through the ChatRunner with a scripted model.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.runs import task_store as ts
from engine.agents.runs import turn_journal as tj
from engine.agents.loop.agent_loop import AgentLoop
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.review.evidence_port import TestRun, TurnEvidence
from engine.agents.review.findings import Finding
from engine.api.routes.chat import runs as routes_runs
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolResult

MODEL = "m-test"


# --------------------------------------------------------------------------- #
# Helpers (same approach as tests/unit/agents/runs/test_crash_resume.py)
# --------------------------------------------------------------------------- #

class ScriptedModel:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls: list[list[dict]] = []

    def __call__(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        script = self.scripts.pop(0) if self.scripts else [{"message": {"content": "Done."}, "done": True}]

        async def stream():
            for chunk in script:
                if callable(chunk):
                    await chunk()
                else:
                    yield chunk
        return stream()


class DeployTool(Tool):
    """A tool with side effects (not read-only)."""
    name = "deploy"
    description = "Deploys the app"
    input_schema = {"type": "object", "properties": {"target": {"type": "string"}}, "required": []}

    def __init__(self):
        self.runs = 0
        self.hook = None

    async def run(self, arguments, context):
        self.runs += 1
        if self.hook:
            self.hook()
        return ToolResult(output=f"deployed to {arguments.get('target')}")


def offline(services, scripts, tools=None):
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    scripted = ScriptedModel(scripts)
    selected = tools if tools is not None else [services.tools.get("read_file")]

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return list(selected)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = scripted
    services.ollama.embed = nothing
    return scripted


def call_chunk(name, arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def final_chunk(text):
    return {"message": {"content": text}, "done": True, "prompt_eval_count": 120, "eval_count": 30,
            "eval_duration": 1_500_000_000, "done_reason": "stop"}


async def drain(stream):
    events = []
    async for sse in stream:
        events.append(json.loads(sse[6:]))
    return events


async def read_until(stream, event_type):
    events = []
    while True:
        event = json.loads((await stream.__anext__())[6:])
        events.append(event)
        if event["type"] == event_type:
            return events


@pytest.fixture()
def loops(monkeypatch):
    """Every AgentLoop created during the test (to reach the main loop of a turn)."""
    created = []
    original = AgentLoop.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        created.append(self)
    monkeypatch.setattr(AgentLoop, "__init__", init)
    return created


# --------------------------------------------------------------------------- #
# 1. Transactional persistence per step
# --------------------------------------------------------------------------- #

def test_checkpoint_writes_only_changed_parts_in_one_transaction(services):
    from engine.agents.modes.requirements import Requirement, RequirementSet

    chat = services.conversations.create_conversation(model=MODEL)
    store = ts.TaskStore(services.database)
    run_id = store.begin_run(chat["id"], None, request_text="do it", options={"effort": "deep"})
    recorder = ts.TaskRecorder(store, run_id, chat["id"])
    writes = []
    real_write = store.write
    store.write = lambda run, parts=None, events=None, meta=None: (writes.append(dict(parts or {})),
                                                                   real_write(run, parts, events, meta))[1]
    loop = SimpleNamespace(requirements=RequirementSet([Requirement(1, "add greet()")]), attempts=None, debug=None,
                           modified_files=[], _analysis="", verification=None, last_test_ok=None)
    recorder.checkpoint(loop)
    recorder.checkpoint(loop)                                   # nothing changed: nothing written
    loop.requirements.items[0].status = "met"
    recorder.decision("routing", "model m-test")
    recorder.checkpoint(loop)
    assert [sorted(w) for w in writes] == [["requirements"], []] or [sorted(w) for w in writes] == [["requirements"], ["requirements"]]
    assert writes[-1]["requirements"]["items"][0]["status"] == "met"
    assert store.state(run_id)["requirements"]["items"][0]["status"] == "met"
    assert [e["type"] for e in store.events(run_id) if e["kind"] == "decision"] == ["routing"]

    # One transaction: a failure in the middle leaves nothing half-written
    with pytest.raises(KeyError):
        real_write(run_id, {"todos": [{"id": "1", "text": "x"}]}, [{"seq": 99, "kind": "tool"}])   # event without "at"
    assert "todos" not in store.state(run_id)


# --------------------------------------------------------------------------- #
# 2. Crash mid-turn -> resume reloads the state, side effects are listed and protected
# --------------------------------------------------------------------------- #

def test_crash_mid_turn_resume_reloads_state_and_lists_side_effects(services, isolated_settings, loops):
    from engine.agents.modes import debug_mode
    from engine.agents.strategy.attempts import AttemptsLog
    from engine.agents.modes.requirements import RequirementSet

    deploy = DeployTool()
    reader = services.tools.get("read_file")
    offline(services, [[call_chunk("deploy", {"target": "staging"})], [call_chunk("read_file", {"path": "notes.txt"})]],
            tools=[deploy, reader])
    runner = ChatRunner(services)
    started = {}

    def fill_state():
        loop = next(item for item in loops if item._config.stream_to_user)
        loop.requirements = RequirementSet.from_state({"items": [
            {"id": 1, "text": "deploy to staging", "status": "met"}, {"id": 2, "text": "keep the API", "status": "pending"}]})
        loop.attempts = AttemptsLog()
        loop.attempts.observe({"name": "run_tests", "arguments": {"path": "tests"}},
                              ToolResult(output="Tests (pytest): THERE ARE FAILURES - 1 passed, 1 failed, 0 errors, 0 skipped",
                                         ok=False))
        session = loop.debug
        debug_mode.activate(None, session, "boom")
        session.protocol.record_failure("AssertionError: boom", "run_tests tests", "run_tests")
        session.protocol.record_hypotheses(["the cache is stale", "the key is wrong"])
        loop.trace.event("compaction", "task state", problem=False, summary="GOAL: deploy. PENDING: verify the logs.")
    deploy.hook = fill_state

    async def blocked(arguments, context):
        started["event"].set()
        await asyncio.Event().wait()                          # the power goes off here
        return ToolResult(output="never")

    async def scenario():
        started["event"] = asyncio.Event()
        reader.run = blocked
        request = ChatTurnRequest(conversation_id=None, message="Fix the failing test in app.py and deploy the app to staging", model=MODEL,
                                  effort="fast", language="en", full_access=True)
        stream = runner.stream_turn(request)
        events = await read_until(stream, "tool_call")
        conversation_id = events[0]["conversation"]["id"]
        await started["event"].wait()
        run = runner.task_store.latest_run(conversation_id)
        assert run["status"] == ts.RUNNING
        saved = runner.task_store.state(run["id"])
        assert saved["side_effects"][0]["tool"] == "deploy" and saved["side_effects"][0]["ok"]
        assert saved["debug"]["stage"] == "instrument" and saved["requirements"]["items"][0]["status"] == "met"
        assert saved["compaction"]["summaries"] == ["GOAL: deploy. PENDING: verify the logs."]

        # --- reboot: a new engine on the same database file --------------------------------------
        from engine.app.container import build_services
        services2 = build_services(isolated_settings)
        runner2 = ChatRunner(services2)
        tj.recover_interrupted_work(services2, runner2.journal)
        try:
            crashed = runner2.task_store.run(run["id"])
            assert crashed["status"] == ts.CRASH
            scripted = offline(services2, [[final_chunk("Checked: the deploy is already done.")]],
                               tools=[DeployTool(), services2.tools.get("read_file")])
            loops.clear()
            resume = ChatTurnRequest(conversation_id=conversation_id, message="", resume=True, model=MODEL, language="en")
            events2 = await drain(runner2.stream_turn(resume))
            await asyncio.sleep(0)
            assert not [e for e in events2 if e["type"] == "error"]
            note = next(m["content"] for m in scripted.calls[0] if m["role"] == "user"
                        and m["content"].startswith("[Resuming an interrupted task]"))
            assert "[Saved task state of the interrupted turn" in note
            assert "1. deploy to staging [met]" in note and "2. keep the API [pending]" in note
            assert "Debugging protocol: stage 'instrument'" in note and "the cache is stale" in note
            assert "run_tests tests -> FAILED" in note
            assert "GOAL: deploy. PENDING: verify the logs." in note
            assert "ALREADY DONE" in note and 'deploy {"target": "staging"} -> OK' in note
            loop2 = next(item for item in loops if item._config.stream_to_user)
            # The checklist came back (the end-of-turn check then re-evaluates its statuses)
            assert [r.text for r in loop2.requirements.items] == ["deploy to staging", "keep the API"]
            assert loop2.attempts.attempts and loop2.debug.protocol.stage == "instrument"
            assert loop2.debug.protocol.hypotheses == ["the cache is stale", "the key is wrong"]
            assert loop2._repeats_completed_action({"name": "deploy", "arguments": {"target": "staging"}})
            assert not loop2._repeats_completed_action({"name": "deploy", "arguments": {"target": "prod"}})
            resumed = runner2.task_store.latest_run(conversation_id)
            assert resumed["resumed_from"] == run["id"] and resumed["status"] == ts.FINISHED
            restored = next(e for e in runner2.task_store.events(resumed["id"]) if e.get("type") == "resume")
            # The Intent Contract of the interrupted turn comes back too (agent.intent_contract, on by default)
            assert restored["parts"] == ["requirements", "intent", "attempts", "debug"]
            assert loop2.intent is not None
        finally:
            services2.database.close()
            for task in list(runner._active.values()):
                task.cancel()
            await asyncio.sleep(0.05)

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# 3. Handoff: export / import of the task state
# --------------------------------------------------------------------------- #

def test_export_and_import_of_the_task_state(services):
    offline(services, [[final_chunk("Resumed from the handoff.")]])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)
    store = runner.task_store
    run_id = store.begin_run(chat["id"], None, request_text="Refactor the parser", options={"model": MODEL, "effort": "fast"})
    store.write(run_id, {"requirements": {"items": [{"id": 1, "text": "parser handles empty input", "status": "unmet"}]},
                         "side_effects": [{"tool": "run_shell", "arguments": '{"command": "pip install x"}', "ok": True,
                                           "result": "installed", "signature": ts.action_signature("run_shell", {"command": "pip install x"})}]})
    store.mark(run_id, ts.CRASH)
    exported = store.export_state(run_id)
    assert exported["format"] == ts.STATE_FORMAT and exported["request"] == "Refactor the parser"
    json.dumps(exported)                                         # plain JSON

    with pytest.raises(ValueError):
        store.import_state(chat["id"], None, {"format": "something else"})
    result = routes_runs.import_task_state(services, runner, json.loads(json.dumps(exported)), None)
    target = result["conversation_id"]
    assert target != chat["id"] and store.run(result["run_id"])["status"] == ts.IMPORTED
    info = runner.journal.interrupted(target)
    assert info["turn"] and info["reason"] == tj.REASON_HANDOFF

    scripted = offline(services, [[final_chunk("Resumed from the handoff.")]])

    async def scenario():
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=target, message="continue", model=MODEL,
                                                                language="en")))
        await asyncio.sleep(0)
        return events

    events = asyncio.run(scenario())
    assert not [e for e in events if e["type"] == "error"]
    note = next(m["content"] for m in scripted.calls[0] if m["role"] == "user" and "[Resuming" in m["content"])
    assert "Refactor the parser" in note and "parser handles empty input [unmet]" in note and "pip install x" in note
    assert "handed over" in note


# --------------------------------------------------------------------------- #
# 4. Per-chat trace override
# --------------------------------------------------------------------------- #

def test_per_chat_trace_mode_overrides_the_setting(services):
    from engine.agents.runs.turn_trace import list_traces, traces_root

    services.settings.agent.trace = "off"
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)
    assert ts.chat_trace_mode(services, chat["id"]) is None
    assert runner.task_store.set_trace_mode(chat["id"], "always") == "always"
    assert runner.task_store.set_trace_mode(chat["id"], "bogus") is None          # unknown = back to the setting
    runner.task_store.set_trace_mode(chat["id"], "always")
    offline(services, [[final_chunk("Hello!")]])

    async def scenario():
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message="hi", model=MODEL,
                                                              effort="fast", language="en")))

    asyncio.run(scenario())
    traces = list_traces(traces_root(services.settings), chat["id"])
    assert len(traces) == 1
    run = runner.task_store.latest_run(chat["id"])
    assert run["trace_files"] == [traces[0]["name"]]
    # Another chat follows the setting ("off"): no trace
    other = services.conversations.create_conversation(model=MODEL)
    offline(services, [[final_chunk("Hello again!")]])

    async def scenario2():
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=other["id"], message="hi", model=MODEL,
                                                              effort="fast", language="en")))
    asyncio.run(scenario2())
    assert list_traces(traces_root(services.settings), other["id"]) == []


# --------------------------------------------------------------------------- #
# 5. Run page data: new and old turns; API
# --------------------------------------------------------------------------- #

def test_run_page_for_an_old_turn_uses_transcript_and_traces(services):
    from engine.agents.runs.turn_trace import TurnTrace, traces_root

    chat = services.conversations.create_conversation(model=MODEL)
    store = ts.TaskStore(services.database)
    services.task_store = store
    conversations = services.conversations
    user = conversations.add_message(chat["id"], "user", "read the notes")
    call = {"id": "c1", "name": "read_file", "arguments": {"path": "notes.txt"}}
    conversations.add_message(chat["id"], "assistant", "", tool_calls=[call], model=MODEL)
    conversations.add_message(chat["id"], "tool", "hello world", tool_call_id="c1", tool_name="read_file", tool_ok=True)
    answer = conversations.add_message(chat["id"], "assistant", "It says hello.", model=MODEL)
    trace = TurnTrace(traces_root(services.settings), chat["id"], "always")
    trace.record_call(model=MODEL, options={"num_ctx": 4096}, messages=[{"role": "user", "content": "read the notes"}],
                      tools=[], final={"prompt_eval_count": 50, "eval_count": 10, "eval_duration": 1_000_000_000,
                                       "done_reason": "stop"}, wall_s=1.2)
    trace.event("context_almost_full", "context almost full")
    trace.flush()

    listed = routes_runs.list_runs(services, chat["id"])
    assert [item["source"] for item in listed] == ["transcript"] and listed[0]["status"] == ts.FINISHED
    run_id = routes_runs.run_id_for_message(services, chat["id"], answer["id"])
    assert run_id == routes_runs.DERIVED_PREFIX + user["id"]
    view = routes_runs.run_view(services, chat["id"], run_id)
    assert set(view) >= {"run", "timeline", "state", "summary", "traces", "available", "notes", "cards"}
    assert view["available"] == {"store": False, "trace": True, "transcript": True} and view["notes"]
    kinds = [e["kind"] for e in view["timeline"]]
    assert "model_call" in kinds and "tool" in kinds and "decision" in kinds
    model_call = next(e for e in view["timeline"] if e["kind"] == "model_call")
    assert model_call["prompt_tokens"] == 50 and model_call["tokens_per_s"] == 10.0 and model_call["num_ctx"] == 4096
    assert routes_runs.run_view(services, chat["id"], "msg-missing") is None
    json.dumps(view)


def test_runs_api_shape_and_trace_setting(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as api:
        services = api.app.state.services
        chat = api.post("/api/conversations", json={}).json()
        services.conversations.add_message(chat["id"], "user", "hello")
        answer = services.conversations.add_message(chat["id"], "assistant", "hi", model=MODEL)
        listed = api.get(f"/api/runs/{chat['id']}").json()["runs"]
        assert len(listed) == 1 and listed[0]["source"] == "transcript"
        view = api.get(f"/api/runs/{chat['id']}/message/{answer['id']}").json()
        assert view["run"]["request"] == "hello" and view["summary"]["model_calls"] == 1
        assert api.get(f"/api/runs/{chat['id']}/run/{listed[0]['id']}/export").headers["content-disposition"].startswith("attachment")
        assert api.get(f"/api/runs/{chat['id']}/run/{listed[0]['id']}/task-state").status_code == 404
        assert api.get(f"/api/runs/{chat['id']}/run/unknown").status_code == 404
        assert api.get(f"/api/runs/{chat['id']}/trace").json()["mode"] is None
        assert api.put(f"/api/runs/{chat['id']}/trace", json={"mode": "always"}).json() == {"mode": "always"}
        assert api.put(f"/api/runs/{chat['id']}/trace", json={"mode": "loud"}).status_code == 400
        assert api.put(f"/api/runs/{chat['id']}/trace", json={"mode": "default"}).json() == {"mode": None}
        assert api.post("/api/runs/import", json={"state": {"format": "x"}}).status_code == 400
        # Another user sees nothing
        token = api.post("/api/auth/register", json={"username": "other", "password": "secret1234-test-passphrase"}).json()["token"]
        assert api.get(f"/api/runs/{chat['id']}", headers={"Authorization": f"Bearer {token}"}).status_code == 404


# --------------------------------------------------------------------------- #
# 6. Delivery report from synthetic evidence
# --------------------------------------------------------------------------- #

def _report_context(tmp_path, services):
    return SimpleNamespace(conversation_id="chat-x", project_root=tmp_path, code_root=tmp_path, services=services)


def test_delivery_report_never_claims_without_evidence(tmp_path):
    from engine.agents.review.delivery import build_report

    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    (tmp_path / ".git").mkdir()
    source = tmp_path / "calc.py"
    source.write_text("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
    original = "def add(a, b):\n    return a + b\n"
    services = SimpleNamespace(
        checkpoints=SimpleNamespace(turn_changes=lambda cid: [(source, original)],
                                    list=lambda cid: [{"id": 3, "label": "x", "created_at": "", "files": [str(source)]}]),
        working_memory=SimpleNamespace(get=lambda cid: "## Plan\n- add sub() next to add()\n"))
    loop = SimpleNamespace(modified_files=[source], requirements=None, tool_log=[], tool_outputs=[],
                           turn_review=SimpleNamespace(evidence=TurnEvidence(edits=1), findings=[], skipped=[], sent_to_fix=set()))
    report = build_report(services, loop, _report_context(tmp_path, services), "Add sub()")
    assert report["kind"] == "delivery_report" and report["goal"]["request"] == "Add sub()"
    assert report["files"] == [{"path": "calc.py", "added": 3, "removed": 0, "new": False, "deleted": False, "line": 3,
                                "snippet": report["files"][0]["snippet"], "language": "python"}]
    assert "def sub" in report["files"][0]["snippet"]
    assert report["tests"]["status"] == "not_run" and report["tests"]["runs"] == []        # no evidence: no claim
    assert {"kind": "tests_not_run", "text": ""} in report["limits"]
    assert report["decisions"][0] == {"type": "plan", "text": "add sub() next to add()"}
    assert report["undo"]["checkpoint"] == 3 and report["undo"]["git"]
    assert "git restore -- calc.py" in report["undo"]["commands"]
    assert {"kind": "test", "command": "python -m pytest -q"} in report["try"]
    json.dumps(report)

    # Evidence: a passing run after the last change; a run before a later change is "stale"
    loop.turn_review.evidence = TurnEvidence(edits=1, test_runs=[TestRun(ok=True, passed=4, after_last_edit=True)])
    assert build_report(services, loop, _report_context(tmp_path, services), "x")["tests"]["status"] == "passed"
    loop.turn_review.evidence = TurnEvidence(edits=2, test_runs=[TestRun(ok=True, passed=4, after_last_edit=False)])
    stale = build_report(services, loop, _report_context(tmp_path, services), "x")
    assert stale["tests"]["status"] == "stale" and {"kind": "tests_stale", "text": ""} in stale["limits"]
    # Findings: unverified ones are limits, confirmed ones are checks
    unverified = Finding("high", "made-up bug", "calc.py:99", file="calc.py", line=99, verification="unverified")
    confirmed = Finding("medium", "sub ignores floats", "calc.py:4", file="calc.py", line=4, verification="confirmed")
    loop.turn_review.findings, loop.turn_review.sent_to_fix = [unverified, confirmed], {1}
    report = build_report(services, loop, _report_context(tmp_path, services), "x")
    assert [row["kind"] for row in report["checks"]] == ["findings", "findings_unverified"]
    assert any(row["kind"] == "finding_unverified" and "made-up bug" in row["text"] for row in report["limits"])
    assert not any(row["kind"] == "finding_open" for row in report["limits"])


# --------------------------------------------------------------------------- #
# 7. Re-check of the reviewer's findings
# --------------------------------------------------------------------------- #

def test_finding_verification_confirmed_and_unconfirmed(tmp_path):
    from engine.agents.review.finding_check import verify_findings

    (tmp_path / "calc.py").write_text("def div(a, b):\n    return a / b\n")

    def finding(message, evidence, file="", line=None, severity="high"):
        return Finding(severity, message, evidence, file=file, line=line)

    quoted_ok = finding("`return a / b` divides by zero when b is 0", "calc.py:2", "calc.py", 2)
    missing_file = finding("wrong import", "utils.py:3", "utils.py", 3)
    past_end = finding("off by one", "calc.py:40", "calc.py", 40)
    quote_absent = finding("`math.floor(x)` truncates negatives", "calc.py:2", "calc.py", 2)
    test_fails = finding("test_div fails", "tests/test_calc.py::test_div")
    test_passes = finding("test_mod is failing", "tests/test_calc.py::test_mod")
    needs_model = finding("division by zero not handled", "calc.py:1", "calc.py", 1)
    low = finding("could log more", "calc.py:1", "calc.py", 1, severity="low")
    evidence = TurnEvidence(test_runs=[TestRun(ok=False, passed=1, failed=1, failing=["tests/test_calc.py::test_div"],
                                               after_last_edit=True)])
    asked = []

    async def ask(request, max_answer_tokens=600):
        asked.append(request)
        return "NOT_CONFIRMED: the caller checks b first"

    findings = [quoted_ok, missing_file, past_end, quote_absent, test_fails, test_passes, needs_model, low]
    counts = asyncio.run(verify_findings(findings, tmp_path, evidence, ask=ask))
    assert quoted_ok.verification == "confirmed" and quoted_ok.blocking
    assert missing_file.verification == past_end.verification == quote_absent.verification == "unverified"
    assert not missing_file.blocking and "does not exist" in missing_file.verification_note
    assert test_fails.verification == "confirmed"
    assert test_passes.verification == ""                       # the last run failed: no proof that test_mod passes
    assert needs_model.verification == "unverified" and len(asked) == 1 and "return a / b" in asked[0]
    assert low.verification == "" and low.severity == "low"      # low findings are not re-checked
    assert counts == {"checked": 6, "confirmed": 2, "unverified": 4}

    passing = TurnEvidence(test_runs=[TestRun(ok=True, passed=3, after_last_edit=True)])
    claim = finding("test_mod fails on negatives", "tests/test_calc.py::test_mod")
    asyncio.run(verify_findings([claim], tmp_path, passing))
    assert claim.verification == "unverified"

    async def confirm(request, max_answer_tokens=600):
        return "CONFIRMED - b is never checked"
    real = finding("division by zero not handled", "calc.py:1", "calc.py", 1)
    asyncio.run(verify_findings([real], tmp_path, None, ask=confirm))
    assert real.verification == "confirmed" and real.blocking


def test_unconfirmed_reviewer_findings_are_not_sent_to_fix(tmp_path):
    from engine.agents.review.coordinator import review_coding_turn

    class Session:
        model_name = "m"

        async def start(self, task):
            return ('{"summary": "x", "findings": [{"severity": "high", "message": "crash in helper", '
                    '"evidence": "ghost.py:12"}]}')

        async def follow_up(self, note):
            return ""

    async def factory(steps):
        return Session()

    async def clean(*args, **kwargs):
        return []

    class Loop:
        tool_log, tool_outputs, modified_files, closed_by_system = [], [], [], False
        output_tokens, eval_seconds, runs, notes = 0, 0.0, 0, []

        def add_note(self, text):
            self.notes.append(text)

        async def run(self):
            self.runs += 1
            return "fixed"

    async def emit(event):
        pass

    context = SimpleNamespace(conversation_id="c", project_root=tmp_path, code_root=tmp_path,
                              services=SimpleNamespace(working_memory=SimpleNamespace(get=lambda cid: "")))
    loop = Loop()
    outcome = asyncio.run(review_coding_turn(loop, context, user_text="x", final_text="f", model_name="m",
                                             level="standard", emit=emit, verify=clean, session_factory=factory,
                                             diff_fn=lambda ctx: "+x"))
    assert loop.runs == 0 and not loop.notes                      # the hallucinated finding was not sent to fix
    assert outcome.findings[0].verification == "unverified" and not outcome.sent_to_fix


# --------------------------------------------------------------------------- #
# 8. Multi-turn chat: coding turn with a report card, a second turn, run pages, reproduce
# --------------------------------------------------------------------------- #

def test_multi_turn_chat_with_report_card_run_pages_and_reproduce(services, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "tests").mkdir()
    (project / "pyproject.toml").write_text("[project]\nname='demo'\n")
    scripted = offline(services, [
        [call_chunk("write_file", {"path": "hello.py", "content": "def greet():\n    return 'hi'\n"})],
        [final_chunk("I created hello.py with greet().")],
        [final_chunk("greet() already returns 'hi': nothing else to change.")],
    ], tools=[services.tools.get("write_file"), services.tools.get("read_file")])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(chat["id"], code_folder=str(project))

    def request(text, **extra):
        return ChatTurnRequest(conversation_id=chat["id"], message=text, model=MODEL, effort="fast", language="en",
                               full_access=True, verification="off", **extra)

    async def scenario():
        first = await drain(runner.stream_turn(request("Create the file hello.py with a function greet that returns hi")))
        second = await drain(runner.stream_turn(request("Now check that greet in hello.py still returns hi")))
        await asyncio.sleep(0)
        return first, second

    first, second = asyncio.run(scenario())
    assert not [e for e in first + second if e["type"] == "error"]
    assert (project / "hello.py").read_text() == "def greet():\n    return 'hi'\n"
    messages = services.conversations.list_messages(chat["id"])
    first_answer = next(m for m in messages if m["role"] == "assistant" and m["content"].startswith("I created"))
    report = next(a for a in first_answer["attachments"] if a.get("kind") == "delivery_report")
    assert report["files"][0]["path"] == "hello.py" and report["files"][0]["new"] and report["files"][0]["added"] == 2
    assert report["tests"]["status"] == "not_run"                        # no test ran: the card says so
    assert report["try"] and report["run_id"]
    # Turn 2 went through the history with the card attached (file-less attachment) without problems
    assert len(scripted.calls) == 3 and any("I created hello.py" in str(m.get("content")) for m in scripted.calls[2])
    second_answer = messages[-1]
    assert second_answer["content"].startswith("greet() already")
    assert not any(a.get("kind") == "delivery_report" for a in second_answer.get("attachments") or [])

    # Run pages of both turns
    runs = runner.task_store.runs(chat["id"])
    assert [r["status"] for r in runs] == [ts.FINISHED, ts.FINISHED] and runs[0]["coding"]
    view1 = routes_runs.run_view(services, chat["id"], routes_runs.run_id_for_message(services, chat["id"], first_answer["id"]))
    view2 = routes_runs.run_view(services, chat["id"], routes_runs.run_id_for_message(services, chat["id"], second_answer["id"]))
    assert view1["run"]["id"] == runs[0]["id"] and view2["run"]["id"] == runs[1]["id"]
    kinds1 = [e["kind"] for e in view1["timeline"]]
    assert kinds1.count("model_call") == 2 and "tool" in kinds1 and "patch" in kinds1 and kinds1[-1] == "stop"
    patch = next(e for e in view1["timeline"] if e["kind"] == "patch")
    assert patch["path"] == "hello.py" and patch["added"] == 2 and "+def greet():" in patch["diff"]
    model_call = next(e for e in view1["timeline"] if e["kind"] == "model_call" and e["eval_tokens"])
    assert model_call["tokens_per_s"] == 20.0 and model_call["done_reason"] == "stop" and model_call["num_ctx"] == 8192
    decisions = {e.get("type") for e in view1["timeline"] if e["kind"] == "decision"}
    assert {"effort", "routing", "verification_level"} <= decisions
    assert view1["state"]["files_changed"] == ["hello.py"] and view1["state"]["report"]["id"] == report["id"]
    assert view1["state"]["side_effects"][0]["tool"] == "write_file"
    assert view1["run"]["options"]["effort"] == "fast" and view1["run"]["checkpoint"]
    assert [e["kind"] for e in view2["timeline"]].count("patch") == 0
    assert [r["source"] for r in routes_runs.list_runs(services, chat["id"])] == ["store", "store"]

    # Reproduce turn 1: new chat, same request, model and options
    reproduced = offline(services, [[final_chunk("Reproduced.")]], tools=[services.tools.get("read_file")])

    async def reproduce():
        result, task = await routes_runs.start_reproduction(services, runner, chat["id"], runs[0]["id"], user_id=None)
        await task
        await asyncio.sleep(0)
        return result

    result = asyncio.run(reproduce())
    assert result["conversation_id"] != chat["id"] and result["options"]["effort"] == "fast"
    assert result["options"]["model"] == MODEL and result["options"]["verification"] == "off"
    assert any("restore point" in warning for warning in result["warnings"])
    new_messages = services.conversations.list_messages(result["conversation_id"])
    assert new_messages[0]["content"] == "Create the file hello.py with a function greet that returns hi"
    assert new_messages[-1]["content"] == "Reproduced." and reproduced.calls
    new_run = runner.task_store.latest_run(result["conversation_id"])
    assert new_run["options"]["effort"] == "fast" and new_run["options"]["model"] == MODEL
    assert services.conversations.get_conversation(result["conversation_id"])["code_folder"] == str(project)


def test_the_step_limit_notice_in_the_persons_language_is_still_a_step_limit():
    from engine.api.routes.chat.runs import _derived_status

    for text in ("Ho raggiunto il limite di 8 passaggi senza completare il compito.",
                 "I reached the limit of 8 steps without completing the task."):
        assert _derived_status([{"role": "assistant", "content": text}]) == "step_limit"
