"""
One evaluation run through CarlEgid's normal sub-agent machinery (engine/agents/specialists/specialist_runner.py):
the same path a forked skill takes (agent_skills.forked_skill_task: the skill's instructions fenced as a method that
cannot change any rule, then the task), or the bare task for the baseline, in a FRESH context:

  - its own working folder, <run>/outputs/, as the project root (IsolatedRun: the case's input files are copied
    there first; whatever the agent writes stays there), its own chat (one per job, never listed: no messages);
  - unattended: every permission dialog is refused at once and named in timing.json (nobody can answer it), no
    question to the user, nothing learned (learn off, memory frozen);
  - the model the owner picked (the run model policy of the specialists may still pick another: timing.json names
    the one that ran), a ticket of the engine's model queue like a turn, and the residency policy counts the run as
    a turn so CarlEgid's own background work waits for it;
  - the case's max_turns and timeout_seconds as the step budget and the time limit (capped by the settings).

Written to the run's folder: response.md (the agent's final answer), timing.json (seconds, tokens in and out from the
sub-agent telemetry of the run, steps, tool calls, the status) and metrics.json.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.ids import utc_now_iso
from engine.memory import agent_skills
from engine.memory.skill_evals import workspace
from engine.memory.skill_evals.cases import legacy_file_path

if TYPE_CHECKING:
    from engine.core.service_views import TurnServices

logger = logging.getLogger(__name__)

QUEUE_PARTY = "skill-evals"
OUTPUTS = "outputs"


@dataclass
class RunSpec:
    case: dict
    config: str
    skill: agent_skills.AgentSkill | None     # None: the baseline without the skill
    run_dir: Path
    skill_folder: Path
    model: str
    agent: str
    conversation_id: str
    user_id: str | None
    computer_access: bool
    max_steps: int
    timeout_s: float


class _Meter:
    """The usage service of one run: the sub-agent telemetry's tokens are kept, then passed on."""

    def __init__(self, usage: Any):
        self._usage = usage
        self.prompt_tokens = 0
        self.output_tokens = 0

    def record_agent_run(self, user_id: Any, outcome: Any, prompt_tokens: int = 0, output_tokens: int = 0) -> None:
        self.prompt_tokens += int(prompt_tokens or 0)
        self.output_tokens += int(output_tokens or 0)
        if self._usage is not None:
            self._usage.record_agent_run(user_id, outcome, prompt_tokens, output_tokens)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._usage, name)


class _Metered:
    """The engine's services as one run sees them: everything the same, usage through the run's meter."""

    def __init__(self, services: TurnServices, meter: _Meter):
        self.__dict__["_services"] = services
        self.__dict__["usage"] = meter

    def __getattr__(self, name: str) -> Any:
        return getattr(self.__dict__["_services"], name)


def fork_agent(skill: agent_skills.AgentSkill | None) -> str:
    """The specialist that runs the case: the skill's own (`agent:`, Claude Code's names mapped), else the default."""
    from engine.agents.specialists.specialists import SPECIALISTS

    if skill is None:
        return agent_skills.DEFAULT_FORK_AGENT
    return agent_skills.fork_agent(skill, lambda name: name in SPECIALISTS)


def copy_inputs(case: dict, skill_folder: Path, outputs: Path) -> list[str]:
    """The case's input files copied into the run's working folder; their names there."""
    names = []
    if case.get("source") == "legacy":
        for relative in case.get("files") or []:
            path = legacy_file_path(skill_folder, relative)
            if path is not None:
                shutil.copy2(path, outputs / path.name)
                names.append(path.name)
        return names
    root = Path(case["folder"]) / "files"
    for relative in case.get("files") or []:
        source = workspace.within(root, relative)
        if source is None or not source.is_file():
            continue
        target = outputs / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        names.append(relative)
    return names


def task_text(prompt: str, inputs: list[str]) -> str:
    """The case's prompt as the user would type it, plus where the files are."""
    lines = [prompt.strip(), ""]
    if inputs and "Input files:" not in prompt:
        lines.append(f"Input files: {', '.join(inputs)}")
    lines.append("Work in your current folder: the input files are there, and save there every file you produce.")
    return "\n".join(lines)


async def _quiet(event: Any) -> None:
    return None


def _context(services: TurnServices, spec: RunSpec, outputs: Path, refused: list[str]):
    from engine.integrations.mcp_agents import refusing_emit
    from engine.tools.framework.base import ToolContext

    context = ToolContext(conversation_id=spec.conversation_id, model_name=spec.model, services=services,
                          emit=refusing_emit(services, _quiet, refused), computer_access=spec.computer_access,
                          user_id=spec.user_id, restricted=False, project_root=outputs)
    context.interactive = False
    context.learn = False                 # nothing of a test run becomes a memory or a skill of the owner
    context.freeze_memory = True
    return context


async def _ticket(services: TurnServices, model: str, user_id: str | None):
    try:
        from engine.llm.model_arena import duel
        return await duel.ticket(services, model, user_id, QUEUE_PARTY)
    except Exception as exc:                          # noqa: BLE001 - no queue: the run goes on as a turn would
        logger.debug("Skill evals: no model queue ticket: %s", exc)
        return None, None


async def execute(services: TurnServices, spec: RunSpec) -> dict:
    """Runs one case in one configuration; its result (also written to the run's folder)."""
    from engine.agents.specialists.specialist_runner import IsolatedRun, run_specialist_outcome

    outputs = spec.run_dir / OUTPUTS
    outputs.mkdir(parents=True, exist_ok=True)
    inputs = copy_inputs(spec.case, spec.skill_folder, outputs)
    task = task_text(spec.case["prompt"], inputs)
    if spec.skill is not None:
        task = agent_skills.forked_skill_task(spec.skill, task)
    meter = _Meter(getattr(services, "usage", None))
    metered = _Metered(services, meter)
    refused: list[str] = []
    context = _context(metered, spec, outputs, refused)
    isolation = IsolatedRun(project_root=outputs, services=metered, label=f"skill eval {spec.case['name']}",
                            max_steps=spec.max_steps, kind="skill-eval")
    residency = getattr(services, "residency", None)
    queue, held = await _ticket(services, spec.model, spec.user_id)
    began, clock = utc_now_iso(), time.monotonic()
    report, status, error, outcome = "", "finished", "", None
    if residency is not None:
        residency.turn_started()
    try:
        outcome = await asyncio.wait_for(run_specialist_outcome(spec.agent, task, context, isolation),
                                         timeout=spec.timeout_s)
        report, status = outcome.report or "", str(outcome.status or "finished")
    except asyncio.TimeoutError:
        status, error = "timeout", f"stopped at the time limit ({int(spec.timeout_s)} s)"
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # noqa: BLE001 - one run's crash is its failed result
        logger.warning("Skill eval run %s/%s failed: %s", spec.case["name"], spec.config, exc, exc_info=True)
        status, error = "error", f"{type(exc).__name__}: {exc}"[:400]
    finally:
        if residency is not None:
            residency.turn_finished(spec.model)
        if queue is not None:
            await queue.release(held)
    seconds = round(time.monotonic() - clock, 2)
    timing = {"executor_start": began, "executor_end": utc_now_iso(), "executor_duration_seconds": seconds,
              "total_duration_seconds": seconds, "duration_ms": int(seconds * 1000),
              "tokens_in": meter.prompt_tokens, "tokens_out": meter.output_tokens,
              "total_tokens": meter.prompt_tokens + meter.output_tokens,
              "model": getattr(outcome, "model", "") or spec.model, "agent": spec.agent, "status": status,
              "steps": getattr(outcome, "steps", 0), "tool_calls": getattr(outcome, "tool_calls", 0),
              "failed_calls": getattr(outcome, "failed_calls", 0), "refused_tools": list(dict.fromkeys(refused)),
              "error": error}
    (spec.run_dir / "response.md").write_text(report, encoding="utf-8")
    workspace.write_json(spec.run_dir / "timing.json", timing)
    files = [str(Path(p).name) for p in getattr(outcome, "files", []) or []]
    workspace.write_json(spec.run_dir / "metrics.json", {
        "total_tool_calls": timing["tool_calls"], "total_steps": timing["steps"], "files_created": files,
        "errors_encountered": timing["failed_calls"], "output_chars": len(report), "inputs": inputs})
    return {"response": report, "inputs": inputs, "timing": timing}
