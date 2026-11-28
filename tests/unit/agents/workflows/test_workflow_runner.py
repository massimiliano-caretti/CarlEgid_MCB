"""
The workflow runner with fake agents (T26, engine/agents/workflows/runner.py, starter.py, state.py):

  - parallel children at once up to the width, their outputs addressable by id; a pipeline in order over a list;
  - a schema-breaking report retried; a verify that fails re-runs its target with the reasons, bounded, then stops
    (or continues with on_fail: continue); a loop until its judge passes, bounded;
  - a failed run resumes from its last completed step (the state saved on disk, the run page written);
  - a run as a background task: stop cancels it (saved "stopped", the task stopped, nothing reported);
  - residency: one Ollama slot per model = the fan-out queues; the real agent path takes the background slots.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.delegation import background
from engine.agents.delegation.outcome import FINISHED, SpecialistOutcome
from engine.agents.workflows import starter, state as run_state
from engine.agents.workflows.definition import WorkflowError, parse_workflow
from engine.agents.workflows.runner import AgentResult, WorkflowRunner
from tests.unit.agents.delegation.test_background_agents import FakeResidency, fake_context, fake_services

FAN_OUT = """
steps:
  - id: list
    agent: explorer
    task: list the files
    schema: {type: object, required: [files], properties: {files: {type: array, items: {type: string}}}}
  - id: reviews
    pipeline: {over: "${steps.list.output.files}", max_concurrency: 3, step: {agent: coder, task: "review ${item}"}}
  - id: both
    parallel:
      steps:
        - {id: docs, agent: documents, task: "docs of ${steps.reviews.output}"}
        - {id: tests, agent: coder, task: "tests"}
report: "R: ${steps.docs.output} | ${steps.tests.output}"
"""


class FakeAgents:
    """Answers by the start of the task; records the calls and the most runs at once."""

    def __init__(self, answers=None, delay=0.01):
        self.answers, self.delay = dict(answers or {}), delay
        self.calls: list[tuple[str, str]] = []
        self.active = self.most = 0

    async def __call__(self, agent: str, task: str) -> AgentResult:
        self.calls.append((agent, task))
        self.active += 1
        self.most = max(self.most, self.active)
        try:
            await asyncio.sleep(self.delay)
            for start, answer in self.answers.items():
                if task.startswith(start):
                    return answer(task) if callable(answer) else answer
            return AgentResult(f"done: {task.splitlines()[0]}", steps=2, tool_calls=1, run_id=f"{agent}-{len(self.calls)}")
        finally:
            self.active -= 1


def run(workflow, agents, state=None, width=None, **options):
    state = state or run_state.RunState("workflow-1", workflow.name, inputs=workflow.input_values({}))
    runner = WorkflowRunner(workflow, state, agent=agents, width=width, **options)
    return asyncio.run(runner.run())


FILES = {"list": AgentResult(json.dumps({"files": ["a.py", "b.py", "c.py"]}))}


# --------------------------------------------------------------------------- #
# Fan-outs
# --------------------------------------------------------------------------- #

def test_parallel_and_pipeline_run_as_wide_as_allowed_and_keep_their_order():
    workflow = parse_workflow(FAN_OUT, "fan")
    agents = FakeAgents(FILES)
    state = run(workflow, agents, width=lambda requested: min(requested or 2, 2))
    assert state.status == run_state.DONE and agents.most == 2           # never more than the width
    assert state.steps["reviews"].output == ["done: review a.py", "done: review b.py", "done: review c.py"]
    assert state.steps["both"].output == {"docs": state.steps["docs"].output, "tests": "done: tests"}
    assert state.steps["docs"].output.startswith('done: docs of ["done: review a.py"')
    assert state.report == f"R: {state.steps['docs'].output} | done: tests"
    assert state.cost()["runs"] == 5 and state.cost()["steps"] == 10      # cost: the sub-agents' steps and runs


def test_a_report_that_breaks_its_schema_is_retried_then_fails():
    workflow = parse_workflow("""
steps:
  - {id: list, agent: explorer, task: list, retries: 1,
     schema: {type: object, required: [files], properties: {files: {type: array}}}}
""", "schema")
    answers = iter([AgentResult("not json"), AgentResult('{"files": ["x"]}')])
    state = run(workflow, FakeAgents({"list": lambda task: next(answers)}))
    assert state.status == run_state.DONE and state.steps["list"].output == {"files": ["x"]}
    assert state.steps["list"].attempts == 2
    state = run(workflow, FakeAgents({"list": AgentResult('{"nope": 1}')}))
    assert state.status == run_state.FAILED and state.failed_step == "list"
    assert "missing required property" in state.error or "'files' is a required property" in state.error


# --------------------------------------------------------------------------- #
# Verification and loops
# --------------------------------------------------------------------------- #

VERIFIED = """
steps:
  - {id: draft, agent: coder, task: "write the draft"}
  - {id: check, verify: {target: draft, agent: explorer, criteria: "has tests", max_retries: 2}}
  - {id: after, agent: documents, task: "use ${steps.draft.output}"}
"""


def verdicts(*passes):
    queue = iter(passes)
    return lambda task: AgentResult(json.dumps({"pass": next(queue), "reasons": ["no tests"]}))


def test_a_failed_verify_reruns_its_target_with_the_reasons_then_passes():
    agents = FakeAgents({"Judge": verdicts(False, True)})
    state = run(parse_workflow(VERIFIED, "verified"), agents)
    assert state.status == run_state.DONE and state.steps["check"].output == {"pass": True, "reasons": ["no tests"]}
    drafts = [task for agent, task in agents.calls if task.startswith("write the draft")]
    assert len(drafts) == 2 and "[Verifier feedback]" in drafts[1] and "no tests" in drafts[1]
    assert [agent for agent, _ in agents.calls][-1] == "documents"       # the user of draft waited for the verdict


def test_a_verify_that_keeps_failing_stops_after_its_bounded_retries():
    agents = FakeAgents({"Judge": verdicts(False, False, False, False)})
    state = run(parse_workflow(VERIFIED, "verified"), agents)
    assert state.status == run_state.FAILED and state.failed_step == "check"
    assert len([t for _, t in agents.calls if t.startswith("write the draft")]) == 3     # 1 + max_retries
    assert "did not pass: no tests" in state.error and not any(a == "documents" for a, _ in agents.calls)
    goes_on = parse_workflow(VERIFIED.replace("max_retries: 2", "max_retries: 0, on_fail: continue"), "verified")
    state = run(goes_on, FakeAgents({"Judge": verdicts(False)}))
    assert state.status == run_state.DONE and state.steps["check"].output["pass"] is False


def test_a_loop_runs_until_its_judge_passes_and_is_bounded():
    workflow = parse_workflow("""
steps:
  - id: polish
    loop: {max_iterations: 3, step: {agent: coder, task: "round ${iteration} after ${previous}"},
           until: {agent: explorer, criteria: clean}}
""", "loop")
    agents = FakeAgents({"Judge": verdicts(False, True)})
    state = run(workflow, agents)
    rounds = [task for _, task in agents.calls if task.startswith("round")]
    assert state.status == run_state.DONE and rounds == ["round 1 after ", "round 2 after done: round 1 after "]
    state = run(workflow, FakeAgents({"Judge": verdicts(False, False, False)}))
    assert state.status == run_state.FAILED and "within 3 iterations" in state.error


def test_a_command_judge_and_one_that_cannot_run():
    workflow = parse_workflow("""
steps:
  - {id: code, agent: coder, task: write}
  - {id: tests, verify: {target: code, command: "pytest -q"}}
""", "cmd")

    async def passing(command):
        return True, "3 passed"

    state = run(workflow, FakeAgents(), command=passing)
    assert state.status == run_state.DONE and state.steps["tests"].output == {"pass": True, "reasons": ["3 passed"]}

    async def unavailable(command):
        return None

    state = run(workflow, FakeAgents(), command=unavailable)
    assert state.status == run_state.FAILED and "could not run" in state.error


# --------------------------------------------------------------------------- #
# Resume after a failure
# --------------------------------------------------------------------------- #

def test_a_failed_run_resumes_from_its_last_completed_step(services):
    workflow = parse_workflow(FAN_OUT, "fan")
    broken = FakeAgents({**FILES, "review b.py": AgentResult(ok=False, error="model errors")})
    state = run_state.RunState("workflow-7", "fan", conversation_id="chat-r", inputs={})
    save = lambda current: run_state.save(services, current)
    run(workflow, broken, state=state, save=save)
    assert state.status == run_state.FAILED and state.failed_step == "reviews"
    assert "item 2" in state.error and "resum" in state.report.lower()
    page = run_state.page_path(services, "chat-r", "workflow-7").read_text(encoding="utf-8")
    assert "Status: failed at step reviews" in page and "## list: done" in page
    loaded = run_state.load(services, "chat-r", "workflow-7")
    assert loaded.steps["reviews"].items.keys() >= {"0", "2"}             # the items that did finish are kept
    fixed = FakeAgents()
    run(workflow, fixed, state=loaded, save=save)
    assert loaded.status == run_state.DONE
    tasks = [task for _, task in fixed.calls]
    assert not any(task.startswith("list") for task in tasks)              # step 1 reused, not run again
    assert [task for task in tasks if task.startswith("review")] == ["review b.py"]
    assert run_state.load(services, "chat-r", "workflow-7").status == run_state.DONE


def test_resumable_refuses_a_running_done_or_changed_run(services):
    workflow = parse_workflow(FAN_OUT, "fan")
    done = run_state.RunState("workflow-8", "fan", conversation_id="chat-x", status=run_state.DONE,
                              digest=workflow.digest)
    run_state.save(services, done)
    with pytest.raises(WorkflowError, match="completed"):
        starter.resumable(services, "chat-x", "workflow-8")
    with pytest.raises(WorkflowError, match="no failed or stopped run of fan"):
        starter.resumable(services, "chat-x", "last", "fan")
    failed = run_state.RunState("workflow-9", "fan", conversation_id="chat-x", status=run_state.FAILED, digest="old")
    run_state.save(services, failed)
    assert starter.resumable(services, "chat-x", "last", "fan").run_id == "workflow-9"
    with pytest.raises(WorkflowError, match="changed since run workflow-9"):
        asyncio.run(starter.resume(fake_context(services), workflow, failed, agent=FakeAgents()))


# --------------------------------------------------------------------------- #
# A background task: stop; residency
# --------------------------------------------------------------------------- #

def test_a_background_run_is_stopped_and_saved_as_stopped(tmp_path):
    services = fake_services(tmp_path)
    workflow = parse_workflow(FAN_OUT, "fan")

    async def scenario():
        gate = asyncio.Event()

        async def blocked(agent, task):
            gate.set()
            await asyncio.sleep(60)
            return AgentResult("never")

        run_id, task = await starter.start(fake_context(services), workflow, agent=blocked)
        await gate.wait()
        stopped = await starter.stop(services, "chat-1", run_id)
        await asyncio.sleep(0.05)
        return run_id, task, stopped

    run_id, task, stopped = asyncio.run(scenario())
    assert stopped and task.status == "stopped" and task.label == "workflow fan" and task.command == run_id
    saved = run_state.load(services, "chat-1", run_id)
    assert saved.status == run_state.STOPPED and saved.steps["list"].status == run_state.STOPPED
    assert task.output_path.endswith(f"{run_id}.md")


def test_a_finished_background_run_reports_its_summary(tmp_path):
    services = fake_services(tmp_path)

    async def scenario():
        _, task = await starter.start(fake_context(services), parse_workflow(FAN_OUT, "fan"), agent=FakeAgents(FILES))
        for _ in range(200):
            if not task.running:
                break
            await asyncio.sleep(0.01)
        return task

    task = asyncio.run(scenario())
    assert task.status == "exited" and task.exit_code == 0 and task.summary.startswith("R: done: docs of")
    assert background.agent_line(task).startswith("[Background agent finished] 'workflow fan' (run workflow-")


def test_one_slot_per_model_makes_the_fan_out_queue(tmp_path):
    single = fake_services(tmp_path, FakeResidency(second_slot=False), limit=4)
    double = fake_services(tmp_path, FakeResidency(second_slot=True), limit=4)
    assert starter.hardware_width(single, "m", 3) == 1
    assert starter.hardware_width(double, "m", 3) == 3 and starter.hardware_width(double, "m", 0) == 4
    assert starter.hardware_width(fake_services(tmp_path, None, limit=2), "m", 8) == 2
    agents = FakeAgents(FILES)
    run(parse_workflow(FAN_OUT, "fan"), agents, width=lambda requested: starter.hardware_width(single, "m", requested))
    assert agents.most == 1                                                 # one GPU slot: one after another


def test_the_real_agent_path_takes_the_background_slots(tmp_path, monkeypatch):
    services = fake_services(tmp_path, FakeResidency(second_slot=True), limit=1)
    monkeypatch.setattr(starter, "unknown_agents", lambda workflow, context: [])
    seen = {"active": 0, "most": 0}

    async def outcome(agent, task, context, accept=False):
        seen["active"] += 1
        seen["most"] = max(seen["most"], seen["active"])
        await asyncio.sleep(0.02)
        seen["active"] -= 1
        assert context.interactive is False and context.emit is not None    # detached: nobody to ask
        report = json.dumps({"files": ["a.py", "b.py"]}) if task.startswith("list") else f"ok {task[:10]}"
        return SpecialistOutcome(agent, report, status=FINISHED, steps=1, run_id=f"{agent}-x")

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", outcome)

    async def scenario():
        _, task = await starter.start(fake_context(services), parse_workflow(FAN_OUT, "fan"))
        while task.running:
            await asyncio.sleep(0.01)
        return task

    task = asyncio.run(scenario())
    assert task.exit_code == 0 and seen["most"] == 1                       # agent.background_agents_max = 1


def test_who_may_start_a_workflow(tmp_path):
    services = fake_services(tmp_path)
    workflow = parse_workflow(FAN_OUT, "fan")
    for context, reason in ((fake_context(services, plan_mode=True), "plan-mode"),
                            (fake_context(services, depth=1), "only the main agent")):
        with pytest.raises(WorkflowError, match=reason):
            asyncio.run(starter.start(context, workflow, agent=FakeAgents()))
    restricted = fake_context(services)
    restricted.restricted = True
    assert "owner's chats" in starter.refusal(restricted)
