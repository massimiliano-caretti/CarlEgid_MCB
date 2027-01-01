"""
The runs of one iteration: every chosen case, in every configuration (with_skill and its baseline: without_skill, or
old_skill after an Improve), repeated N times, then graded, then the benchmark. The order interleaves the
configurations (case 1 with, case 1 without, case 2 with...) so a cancelled job leaves comparable halves.

A run that already has its grading.json is not run again: "Run" on an iteration cancelled halfway finishes it. The
plan (plan.json) is written first; the benchmark is written at the end, and also after a cancel or a failure over
what was graded. history.json gets the iteration's with_skill pass rate.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.memory.skill_evals import benchmark, executor, graders, jobs, workspace
from engine.memory.skill_evals.model_ask import Ask, asker
from engine.memory.skill_evals.target import Target, parse
from engine.memory.skill_evals.workspace import OLD, WITH, WITHOUT

if TYPE_CHECKING:
    from engine.core.service_views import TurnServices

MAX_REPETITIONS = 5
Execute = Callable[[Any, executor.RunSpec], Awaitable[dict]]


class PlanError(ValueError):
    """A run that cannot start (the message says why)."""


@dataclass
class Plan:
    iteration: int
    cases: list[str]
    configs: list[str]
    repetitions: int
    model: str
    grader_model: str
    agent: str = ""
    skill_name: str = ""
    skill_path: str = ""
    max_steps: int = 30
    timeout_s: float = 900.0
    computer_access: bool = True
    parent: int | None = None
    case_data: list[dict] = field(default_factory=list, repr=False)

    def to_json(self) -> dict:
        data = asdict(self)
        data.pop("case_data")
        return data


def make_plan(target: Target, root, cases: list[dict], *, iteration: int | None, baseline: str, repetitions: int,
              model: str, grader_model: str, max_steps: int, timeout_s: float, computer_access: bool) -> Plan:
    """The plan of a run (a new iteration with the skill as it is now, or the iteration named); PlanError."""
    if target.skill is None:
        raise PlanError("the SKILL.md cannot be used: fix it first")
    if not cases:
        raise PlanError("no runnable case: write a case (or fix the ones listed with errors)")
    if not model:
        raise PlanError("choose a model")
    if not 1 <= repetitions <= MAX_REPETITIONS:
        raise PlanError(f"repetitions: 1 to {MAX_REPETITIONS}")
    if baseline not in (WITHOUT, OLD):
        raise PlanError("baseline: without_skill or old_skill")
    known = workspace.iterations(root)
    if iteration is None:
        iteration = fresh_iteration(root, target.text)
    if iteration is None:
        if baseline == OLD:
            raise PlanError("old_skill needs an iteration made by Improve (it keeps the version before)")
        iteration = workspace.new_iteration(root, target.text)
    elif iteration not in known:
        raise PlanError(f"no iteration {iteration}")
    folder = workspace.iteration_dir(root, iteration)
    if baseline == OLD and not workspace.skill_text(folder, previous=True):
        raise PlanError("old_skill needs an iteration made by Improve (it keeps the version before)")
    skill = parse(workspace.skill_text(folder), str(target.path), target.entry["source"]) or target.skill
    plan = Plan(iteration=iteration, cases=[case["name"] for case in cases], configs=[WITH, baseline],
                repetitions=repetitions, model=model, grader_model=grader_model or model,
                agent=executor.fork_agent(skill), skill_name=target.name, skill_path=str(target.path),
                max_steps=max_steps, timeout_s=timeout_s, computer_access=computer_access,
                parent=iteration - 1 if workspace.skill_text(folder, previous=True) else None, case_data=cases)
    return plan


def fresh_iteration(root, text: str) -> int | None:
    """The last iteration when nothing ran in it yet and it tests this very SKILL.md (one an Improve made)."""
    known = workspace.iterations(root)
    if not known:
        return None
    folder = workspace.iteration_dir(root, known[-1])
    return known[-1] if not (folder / "plan.json").exists() and workspace.skill_text(folder) == text else None


def _skills(target: Target, folder) -> dict[str, Any]:
    with_skill = parse(workspace.skill_text(folder), str(target.path), target.entry["source"]) or target.skill
    old = parse(workspace.skill_text(folder, previous=True), str(target.path), target.entry["source"])
    for skill in (with_skill, old):
        if skill is not None:
            skill.files = list(target.skill.files) if target.skill else []
    return {WITH: with_skill, WITHOUT: None, OLD: old}


def _case_timeout(case: dict, plan: Plan) -> float:
    asked = (case.get("settings") or {}).get("timeout_seconds")
    return float(min(int(asked), plan.timeout_s)) if isinstance(asked, int) and asked > 0 else plan.timeout_s


def _case_steps(case: dict, plan: Plan) -> int:
    asked = (case.get("settings") or {}).get("max_turns")
    return int(min(int(asked), plan.max_steps)) if isinstance(asked, int) and asked > 0 else plan.max_steps


async def run_iteration(services: TurnServices, target: Target, plan: Plan, progress: dict, stopping: asyncio.Event,
                        chat_running: Callable[[], bool] | None, *, user_id: str | None = None,
                        execute: Execute | None = None, ask: Ask | None = None, poll_s: float = jobs.POLL_S
                        ) -> dict:
    """The whole iteration; its benchmark summary."""
    root = target.root(services.settings)
    folder = workspace.iteration_dir(root, plan.iteration)
    workspace.write_json(folder / "plan.json", plan.to_json())
    skills = _skills(target, folder)
    ask = ask or asker(services)
    execute = execute or executor.execute
    conversation = services.conversations.create_conversation(title=f"Skill evaluation: {target.name}",
                                                              user_id=user_id, model=plan.model)
    work = [(case, repetition, config) for case in plan.case_data for repetition in range(1, plan.repetitions + 1)
            for config in plan.configs]
    progress.update(total=len(work), done=0, iteration=plan.iteration)
    graded = 0
    try:
        for case, repetition, config in work:
            run = workspace.run_dir(folder, case["name"], config, repetition, plan.repetitions)
            progress["current"] = f"{case['name']} · {config}" + (f" · {repetition}" if plan.repetitions > 1 else "")
            if (run / "grading.json").is_file():
                progress["done"] += 1
                graded += 1
                continue
            await jobs.wait_turn(services, chat_running, progress, stopping, poll_s)
            spec = executor.RunSpec(case=case, config=config, skill=skills[config], run_dir=run,
                                    skill_folder=target.folder, model=plan.model, agent=plan.agent,
                                    conversation_id=conversation["id"], user_id=user_id,
                                    computer_access=plan.computer_access, max_steps=_case_steps(case, plan),
                                    timeout_s=_case_timeout(case, plan))
            result = await execute(services, spec)
            await jobs.wait_turn(services, chat_running, progress, stopping, poll_s)
            began = time.monotonic()
            grading = await graders.grade(case, run / executor.OUTPUTS, result["response"], ask, plan.grader_model,
                                          set(result["inputs"]))
            timing = dict(result["timing"])
            timing["grader_duration_seconds"] = round(time.monotonic() - began, 2)
            workspace.write_json(run / "timing.json", timing)
            grading["timing"] = {key: timing.get(key) for key in ("executor_duration_seconds",
                                                                   "grader_duration_seconds",
                                                                   "total_duration_seconds")}
            grading["execution_metrics"] = {"total_tool_calls": timing.get("tool_calls"),
                                            "total_steps": timing.get("steps"),
                                            "errors_encountered": timing.get("failed_calls"),
                                            "refused_tools": timing.get("refused_tools")}
            workspace.write_json(run / "grading.json", grading)
            progress["done"] += 1
            graded += 1
    finally:
        summary = None
        if graded:
            data = benchmark.build(folder, {**plan.to_json(), "cases": plan.cases})
            summary = data["run_summary"]
            rate = (summary.get(WITH) or {}).get("pass_rate") or {}
            workspace.record_history(root, plan.iteration, rate.get("mean"), plan.parent,
                                     "baseline" if plan.parent is None else "measured")
        progress["benchmark"] = summary
    return {"iteration": plan.iteration, "benchmark": summary}
