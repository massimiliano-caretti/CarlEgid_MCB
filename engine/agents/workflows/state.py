"""
The state of one workflow run on disk and its run page.

  <workspace>/<chat>/.subagents/workflows/<run>.json   the run: workflow name, file, digest, inputs, the starting
                                                       chat's facts (model, project, access: a resume from the run
                                                       page rebuilds its context from them), status, every
                                                       step's status / output / error / attempts / cost, the report
  <workspace>/<chat>/.subagents/runs/<run>.md          the run page in Markdown (progress per step, outputs, failures,
                                                       cost, the report): the background task's output file, so the
                                                       chat's wake note names it; its stem takes the run id in the
                                                       chat's id space of the sub-agent runs (run_records.run_ids)
Saved atomically after every step: a run that failed or was stopped resumes from its last completed step (runner.py
skips the steps, parallel children and pipeline items already done). The JSON is the body of the run page route.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.delegation.background import runs_folder, write_report
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

PENDING, RUNNING, DONE, FAILED, STOPPED, SKIPPED = "pending", "running", "done", "failed", "stopped", "skipped"
WORKFLOWS_FOLDER = "workflows"
MAX_PAGE_OUTPUT_CHARS = 1500


# --------------------------------------------------------------------------- #
# The state
# --------------------------------------------------------------------------- #

@dataclass
class StepState:
    status: str = PENDING
    output: Any = None
    error: str = ""
    attempts: int = 0
    seconds: float = 0.0
    steps: int = 0                     # cost: model steps of its sub-agents
    tool_calls: int = 0
    runs: list[str] = field(default_factory=list)     # the sub-agent run ids
    items: dict[str, Any] = field(default_factory=dict)   # pipeline: index -> output; parallel: child id -> output
    verdict: dict | None = None        # verify / loop: the last judgement


@dataclass
class RunState:
    run_id: str
    workflow: str
    path: str = ""
    digest: str = ""
    conversation_id: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)  # model, project, access of the chat that started it
    status: str = PENDING
    steps: dict[str, StepState] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    report: str = ""
    error: str = ""
    failed_step: str = ""
    created: float = field(default_factory=time.time)
    updated: float = 0.0

    def step(self, step_id: str) -> StepState:
        return self.steps.setdefault(step_id, StepState())

    def cost(self) -> dict[str, Any]:
        return {"seconds": round(sum(s.seconds for s in self.steps.values()), 1),
                "steps": sum(s.steps for s in self.steps.values()),
                "tool_calls": sum(s.tool_calls for s in self.steps.values()),
                "runs": sum(len(s.runs) for s in self.steps.values())}

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["cost"] = self.cost()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "RunState":
        steps = {key: StepState(**{k: v for k, v in value.items() if k in StepState.__dataclass_fields__})
                 for key, value in (data.get("steps") or {}).items()}
        fields = {key: value for key, value in data.items() if key in cls.__dataclass_fields__ and key != "steps"}
        return cls(**fields, steps=steps)


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def _valid(run_id: str) -> bool:
    return bool(run_id) and "/" not in run_id and "\\" not in run_id and not run_id.startswith(".")


def state_path(services: SettingsView, conversation_id: str, run_id: str) -> Path | None:
    folder = runs_folder(services, conversation_id)
    return folder.parent / WORKFLOWS_FOLDER / f"{run_id}.json" if folder is not None and _valid(run_id) else None


def page_path(services: SettingsView, conversation_id: str, run_id: str) -> Path | None:
    folder = runs_folder(services, conversation_id)
    return folder / f"{run_id}.md" if folder is not None and _valid(run_id) else None


def save(services: SettingsView, state: RunState) -> None:
    """The state and its page (never raises: a run is never failed by its bookkeeping)."""
    state.updated = time.time()
    path = state_path(services, state.conversation_id, state.run_id)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state.to_dict(), ensure_ascii=False, default=str), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        logger.warning("Workflow run %s not saved: %s", state.run_id, exc)
    write_report(page_path(services, state.conversation_id, state.run_id), page(state))


def load(services: SettingsView, conversation_id: str, run_id: str) -> RunState | None:
    path = state_path(services, conversation_id, str(run_id or "").strip())
    if path is None or not path.is_file():
        return None
    try:
        return RunState.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as exc:
        logger.debug("Workflow run %s not readable: %s", run_id, exc)
        return None


def runs_of(services: SettingsView, conversation_id: str) -> list[RunState]:
    """The chat's workflow runs, newest first."""
    folder = runs_folder(services, conversation_id)
    folder = folder.parent / WORKFLOWS_FOLDER if folder is not None else None
    if folder is None or not folder.is_dir():
        return []
    found = [load(services, conversation_id, path.stem) for path in folder.glob("*.json")]
    return sorted([run for run in found if run is not None], key=lambda run: run.created, reverse=True)


# --------------------------------------------------------------------------- #
# The run page
# --------------------------------------------------------------------------- #

def _shown(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1, default=str)
    return text if len(text) <= MAX_PAGE_OUTPUT_CHARS else text[:MAX_PAGE_OUTPUT_CHARS].rstrip() + "\n[... cut]"


def page(state: RunState) -> str:
    """The run page in Markdown: one section per step in execution order, the cost, the report."""
    cost = state.cost()
    lines = [f"# Workflow {state.workflow} (run {state.run_id})", "",
             f"Status: {state.status}" + (f" at step {state.failed_step}" if state.failed_step else ""),
             f"Cost: {cost['runs']} sub-agent runs, {cost['steps']} model steps, {cost['tool_calls']} tool calls, "
             f"{cost['seconds']} s", ""]
    if state.inputs:
        lines += ["Inputs: " + ", ".join(f"{key}={value}" for key, value in state.inputs.items()), ""]
    if state.error:
        lines += [f"Error: {state.error}", ""]
    for step_id in state.order or list(state.steps):
        step = state.steps.get(step_id) or StepState()
        lines.append(f"## {step_id}: {step.status}" + (f" ({step.attempts} attempts)" if step.attempts > 1 else ""))
        if step.runs:
            lines.append(f"Runs: {', '.join(step.runs)} · {step.steps} steps · {step.tool_calls} tool calls · "
                         f"{round(step.seconds, 1)} s")
        if step.error:
            lines.append(f"Failure: {step.error}")
        if step.verdict:
            lines.append(f"Verdict: {'pass' if step.verdict.get('pass') else 'fail'}; "
                         + "; ".join(str(r) for r in step.verdict.get("reasons") or []))
        if step.output is not None:
            lines += ["", _shown(step.output)]
        lines.append("")
    if state.report:
        lines += ["## Report", "", state.report, ""]
    return "\n".join(lines)
