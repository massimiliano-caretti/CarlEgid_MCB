"""
SKC-2, the runs (engine/memory/skill_evals/runs.py, executor.py, jobs.py) with a fake sub-agent and a fake grader:

  - one run goes through the specialist runner exactly as a forked skill does: the with_skill task is
    agent_skills.forked_skill_task (the instructions fenced with SKILL_GUARD), the baseline the bare task; a fresh
    context in the run's own working folder (IsolatedRun), unattended (learn off, memory frozen, not interactive),
    the input files copied there, a model queue ticket and the residency counting it as a turn, the tokens from the
    sub-agent telemetry, refused dialogs and the time limit written to timing.json;
  - an iteration writes the skill-creator layout (iteration-N/<case>/<config>/[run-K/]), interleaves the
    configurations, grades every run, builds benchmark.json and history.json; a graded run is not run again;
  - the job waits while a chat turn runs, refuses a second job, and a cancel keeps what was finished;
  - the plan refuses what cannot run (no case, old_skill without an Improve, too many repetitions).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.delegation.outcome import SpecialistOutcome
from engine.core import stream_events
from engine.memory import agent_skills
from engine.memory.skill_evals import cases, executor, jobs, runs, target, workspace

CASE = {"name": "sum-orders", "prompt": "Summarise orders.csv", "expected_outcome": "the total",
        "graders": [{"statement": "states the total"}, {"type": "file_exists", "path": "summary.md",
                                                         "statement": "writes summary.md"}],
        "files": [{"name": "orders.csv", "text": "qty\n2\n"}]}


def run(coroutine):
    return asyncio.run(coroutine)


def located(world):
    return target.locate(world.services, world.path, None)


def plan_of(world, found, **changes):
    loaded = cases.runnable(cases.load_cases(found.folder, found.name)["cases"])
    options = {"iteration": None, "baseline": "without_skill", "repetitions": 1, "model": "chat-model",
               "grader_model": "judge", "max_steps": 30, "timeout_s": 60, "computer_access": True, **changes}
    return runs.make_plan(found, found.root(world.services.settings), loaded, **options)


def grade_all_passed(world, count=50):
    world.client.answers += ['{"results": [{"index": 1, "passed": true, "evidence": "it says 5"}]}'] * count


def test_one_run_goes_through_the_specialist_runner_like_a_forked_skill(world, monkeypatch):
    cases.write_case(located(world).folder, CASE, "csv-summary")
    found = located(world)
    seen = {}

    async def fake_runner(agent, task, context, isolation=None, accept=False):
        seen.update(agent=agent, task=task, context=context, isolation=isolation)
        (isolation.project_root / "summary.md").write_text("total 2")
        await context.emit(stream_events.StreamEvent("permission_request", {"tool": "run_shell", "request_id": "r1"}))
        isolation.services.usage.record_agent_run(None, None, 120, 30)
        return SpecialistOutcome(agent, "Wrote summary.md", steps=3, tool_calls=2, model="chat-model")

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", fake_runner)
    loaded = cases.load_cases(found.folder, found.name)["cases"][0]
    run_dir = world.tmp / "run"
    spec = executor.RunSpec(case=loaded, config="with_skill", skill=found.skill, run_dir=run_dir,
                            skill_folder=found.folder, model="chat-model", agent="coder", conversation_id="chat1",
                            user_id=None, computer_access=True, max_steps=12, timeout_s=60)
    result = run(executor.execute(world.services, spec))
    context, isolation = seen["context"], seen["isolation"]
    assert seen["agent"] == "coder" and agent_skills.SKILL_GUARD in seen["task"]
    assert "Read the CSV, sum the revenue" in seen["task"] and "Input files: orders.csv" in seen["task"]
    assert isolation.project_root == run_dir / "outputs" and context.project_root == run_dir / "outputs"
    assert isolation.max_steps == 12 and isolation.kind == "skill-eval"
    assert context.learn is False and context.freeze_memory is True and context.interactive is False
    assert (run_dir / "outputs" / "orders.csv").read_text() == "qty\n2\n"
    timing = json.loads((run_dir / "timing.json").read_text())
    assert (timing["tokens_in"], timing["tokens_out"], timing["total_tokens"]) == (120, 30, 150)
    assert timing["refused_tools"] == ["run_shell"] and timing["status"] == "finished" and timing["steps"] == 3
    assert (run_dir / "response.md").read_text() == "Wrote summary.md" and result["inputs"] == ["orders.csv"]
    assert world.services.residency.started == world.services.residency.finished == 1
    assert world.services.model_queue.held == ["chat-model@skill-evals"] and world.services.model_queue.released == 1
    baseline = executor.RunSpec(**{**spec.__dict__, "skill": None, "config": "without_skill",
                                   "run_dir": world.tmp / "base"})
    run(executor.execute(world.services, baseline))
    assert agent_skills.SKILL_GUARD not in seen["task"] and seen["task"].startswith("Summarise orders.csv")


def test_a_run_past_its_time_limit_is_stopped_and_said_so(world, monkeypatch):
    cases.write_case(located(world).folder, CASE, "csv-summary")
    found = located(world)

    async def slow(agent, task, context, isolation=None, accept=False):
        await asyncio.sleep(5)

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome", slow)
    loaded = cases.load_cases(found.folder, found.name)["cases"][0]
    spec = executor.RunSpec(case=loaded, config="without_skill", skill=None, run_dir=world.tmp / "r",
                            skill_folder=found.folder, model="m", agent="coder", conversation_id="c", user_id=None,
                            computer_access=False, max_steps=5, timeout_s=0.05)
    result = run(executor.execute(world.services, spec))
    assert result["timing"]["status"] == "timeout" and "time limit" in result["timing"]["error"]
    assert world.services.residency.finished == 1


def fake_execute(log, write=True):
    async def execute(services, spec):
        log.append((spec.case["name"], spec.config, spec.run_dir.name, spec.skill is not None))
        outputs = spec.run_dir / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        if write and spec.skill is not None:
            (outputs / "summary.md").write_text("total 2")
        timing = {"total_duration_seconds": 3.0 if spec.skill else 2.0, "total_tokens": 100, "status": "finished"}
        workspace.write_json(spec.run_dir / "timing.json", timing)
        return {"response": "done", "inputs": ["orders.csv"], "timing": timing}
    return execute


def test_an_iteration_writes_the_layout_grades_and_benchmarks(world):
    found = located(world)
    cases.write_case(found.folder, CASE, "csv-summary")
    cases.write_case(found.folder, {**CASE, "name": "empty-file"}, "csv-summary")
    found = located(world)
    plan = plan_of(world, found, repetitions=2)
    grade_all_passed(world)
    log, progress = [], {"done": 0}
    result = run(runs.run_iteration(world.services, found, plan, progress, asyncio.Event(), lambda: False,
                                    execute=fake_execute(log)))
    root = found.root(world.services.settings)
    folder = workspace.iteration_dir(root, 1)
    assert [entry[:3] for entry in log[:4]] == [("empty-file", "with_skill", "run-1"), ("empty-file", "without_skill", "run-1"),
                                                ("empty-file", "with_skill", "run-2"), ("empty-file", "without_skill", "run-2")]
    grading = json.loads((folder / "sum-orders" / "with_skill" / "run-1" / "grading.json").read_text())
    assert grading["summary"]["pass_rate"] == 1.0 and grading["timing"]["executor_duration_seconds"] is None
    base = json.loads((folder / "sum-orders" / "without_skill" / "run-2" / "grading.json").read_text())
    assert base["summary"]["pass_rate"] == 0.5                       # no summary.md without the skill
    summary = result["benchmark"]
    assert summary["with_skill"]["pass_rate"]["mean"] == 1.0 and summary["delta"]["pass_rate"] == "+0.50"
    assert (folder / "benchmark.md").is_file() and (folder / "skill.md").read_text() == found.text
    assert json.loads((folder / "plan.json").read_text())["configs"] == ["with_skill", "without_skill"]
    history = json.loads((root / "history.json").read_text())
    assert history["iterations"][0]["version"] == "v0" and history["current_best"] == "v0"
    assert progress["done"] == progress["total"] == 8 and len(world.services.conversations.created) == 1
    log.clear()
    run(runs.run_iteration(world.services, found, plan, {"done": 0}, asyncio.Event(), None, execute=fake_execute(log)))
    assert log == []                                                 # every run already graded: nothing again


def test_plans_refuse_what_cannot_run(world):
    found = located(world)
    with pytest.raises(runs.PlanError, match="no runnable case"):
        plan_of(world, found)
    cases.write_case(found.folder, CASE, "csv-summary")
    found = located(world)
    with pytest.raises(runs.PlanError, match="repetitions"):
        plan_of(world, found, repetitions=6)
    with pytest.raises(runs.PlanError, match="old_skill needs"):
        plan_of(world, found, baseline="old_skill")
    assert workspace.iterations(found.root(world.services.settings)) == []      # nothing left behind
    first = plan_of(world, found)
    assert first.iteration == 1 and first.agent == "coder" and first.parent is None
    assert plan_of(world, found).iteration == 1                       # nothing ran yet: the same fresh iteration
    workspace.write_json(workspace.iteration_dir(found.root(world.services.settings), 1) / "plan.json", {})
    assert plan_of(world, found).iteration == 2


def test_the_job_waits_for_the_chat_and_a_cancel_keeps_the_finished_runs(world):
    found = located(world)
    cases.write_case(found.folder, CASE, "csv-summary")
    cases.write_case(found.folder, {**CASE, "name": "second-case"}, "csv-summary")
    found = located(world)
    plan = plan_of(world, found)
    grade_all_passed(world)
    chat = {"on": True}
    log = []

    async def scenario():
        execute = fake_execute(log)

        async def slow_execute(services, spec):
            if len(log) >= 2:
                await asyncio.sleep(10)
            return await execute(services, spec)

        async def work(progress, stopping):
            return await runs.run_iteration(world.services, found, plan, progress, stopping, lambda: chat["on"],
                                            execute=slow_execute, poll_s=0.01)

        started = jobs.start("runs", found.name, work, total=4)
        with pytest.raises(jobs.JobBusy):
            jobs.start("runs", found.name, work)
        await asyncio.sleep(0.05)
        waiting = jobs.state()
        chat["on"] = False
        for _ in range(200):
            await asyncio.sleep(0.01)
            if (jobs.state() or {}).get("done", 0) >= 2:
                break
        await asyncio.sleep(0.05)
        assert jobs.cancel()
        await jobs.settled()
        return started, waiting, jobs.state()

    started, waiting, ended = run(scenario())
    assert started["state"] == "running" and waiting["waiting"] == "chat" and waiting["done"] == 0
    assert ended["state"] == "cancelled" and ended["done"] == 2
    folder = workspace.iteration_dir(found.root(world.services.settings), 1)
    bench = json.loads((folder / "benchmark.json").read_text())
    assert len(bench["runs"]) == 2 and not jobs.running()


def test_busy_names_why_the_machine_is_not_free(world):
    services = world.services
    assert jobs.busy(services, lambda: False) == ""
    services.residency.turn_active = True
    assert jobs.busy(services, None) == jobs.WAIT_CHAT
    services.residency.turn_active = False
    services.ollama.gpu = SimpleNamespace(generation_busy=False, background_holders=["fine-tuning"])
    assert jobs.busy(services, None) == jobs.WAIT_GPU_JOB
    services.ollama.gpu = SimpleNamespace(generation_busy=True, background_holders=[])
    assert jobs.busy(services, None) == jobs.WAIT_GENERATION
