"""
MCP plan block D, the per-agent evaluation: a custom agent works on a fixed set of tasks and every answer is scored
by checks that need no judge model (engine/core/answer_checks.py: the same as GRPO's rewards), so a change to the
agent's file, its model or CarlEgid itself is measured, not guessed.

The set: <data_dir>/agent_evals/<agent>.jsonl, one task per line: {"task": "...", "checks": [{"kind": ...}, ...],
"name": "optional label"}. A run (owner only):
  - in a chat of its own ("Evaluation of <agent>"), read-only: the agent's tools that change nothing; every
    permission dialog refused at once (nobody answers it), no nested delegation;
  - the tasks one after the other; each its status, seconds, steps, the score (0..1) and the checks' detail;
  - the result in <data_dir>/agent_evals/results/<agent>-<time>.json; history() lists them, newest first.

  load_set(settings, agent)        the tasks, ValueError naming the first bad line
  run(services, agent, user_id)    one evaluation (awaited), its result
  start(...) / state(job)          the same in the background, and its progress
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any

from engine.core import answer_checks
from engine.core.service_views import ToolTurn

logger = logging.getLogger(__name__)
FOLDER, RESULTS = "agent_evals", "results"
MAX_TASKS = 100
MAX_TASK_CHARS = 8000
_jobs: dict[str, dict[str, Any]] = {}
_tasks: set[asyncio.Task] = set()


def _folder(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / FOLDER


def _safe(agent: str) -> str:
    name = str(agent or "").strip().lower()
    if not name or not all(char.isalnum() or char in "-_." for char in name) or name.startswith("."):
        raise ValueError("an agent name: letters, digits, - _ .")
    return name


def load_set(settings: Any, agent: str) -> list[dict]:
    path = _folder(settings) / f"{_safe(agent)}.jsonl"
    if not path.is_file():
        raise ValueError(f"no evaluation set: write the tasks in {path} (one JSON object per line: task, checks)")
    tasks = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            task = str(row.get("task") or "").strip()
            checks = row.get("checks")
            checks = checks if isinstance(checks, list) else [checks]
            if not task or not checks or checks == [None]:
                raise ValueError("task and checks are needed")
            tasks.append({"task": task[:MAX_TASK_CHARS], "name": str(row.get("name") or f"task {number}")[:80],
                          "checks": [answer_checks.checked(check) for check in checks]})
        except (ValueError, AttributeError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path.name} line {number}: {exc}") from None
    if not tasks or len(tasks) > MAX_TASKS:
        raise ValueError(f"an evaluation set has 1 to {MAX_TASKS} tasks")
    return tasks


def _definition(services: ToolTurn, agent: str) -> Any:
    from engine.agents.custom.turn import delegate_agents

    found = next((d for d in delegate_agents(services, False, None) if d.name == agent), None)
    if found is None:
        raise ValueError(f"no custom agent named {agent!r} (or agent.custom_agents_delegate is off)")
    return found


async def _quiet(event: Any) -> None:
    return None


def _context(services: ToolTurn, conversation_id: str, user_id: str | None, definition: Any, refused: list[str]):
    from engine.agents.delegation.helpers import MAX_DEPTH
    from engine.integrations.mcp_agents import refusing_emit
    from engine.tools.framework.base import ToolContext

    context = ToolContext(conversation_id=conversation_id, model_name="", services=services,
                          emit=refusing_emit(services, _quiet, refused), computer_access=False, user_id=user_id,
                          restricted=False, project_root=None)
    context.interactive = False
    context.model_name = services.settings.ollama.default_model
    context.delegation_depth = MAX_DEPTH                     # no nested delegation
    context.read_only_agent = True                            # an evaluation changes nothing
    context.custom_agent_definition = definition
    return context


async def run(services: ToolTurn, agent: str, user_id: str | None, progress: dict | None = None) -> dict:
    """One evaluation of the agent on its set: every task's score and the mean; the result file written."""
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    agent = _safe(agent)
    tasks = load_set(services.settings, agent)
    definition = _definition(services, agent)
    chat = services.conversations.create_conversation(title=f"Evaluation of {agent}", user_id=user_id)
    started, rows = time.time(), []
    for index, item in enumerate(tasks):
        if progress is not None:
            progress.update(done=index, total=len(tasks), current=item["name"])
        refused: list[str] = []
        context = _context(services, chat["id"], user_id, definition, refused)
        begun = time.monotonic()
        try:
            outcome = await run_specialist_outcome(agent, item["task"], context)
            report, status, steps, model = outcome.report or "", str(outcome.status), outcome.steps, outcome.model
        except Exception as exc:                              # noqa: BLE001 - one task's crash is its score of 0
            logger.warning("Agent evaluation %s, %s failed: %s", agent, item["name"], exc)
            report, status, steps, model = "", f"error: {type(exc).__name__}", 0, ""
        value = await asyncio.to_thread(answer_checks.score, item["checks"], report)
        rows.append({"name": item["name"], "score": round(value, 3), "status": status, "steps": steps, "model": model,
                     "seconds": round(time.monotonic() - begun, 1), "refused": list(dict.fromkeys(refused)),
                     "report": report[:2000]})
    mean = round(sum(row["score"] for row in rows) / len(rows), 3)
    result = {"agent": agent, "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
              "seconds": round(time.time() - started, 1), "mean": mean, "tasks": rows, "conversation_id": chat["id"],
              "models": sorted({row["model"] for row in rows if row["model"]})}
    folder = _folder(services.settings) / RESULTS
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{agent}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(started))}.json").write_text(
        json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    if progress is not None:
        progress.update(done=len(tasks), total=len(tasks), current="")
    return result


def history(settings: Any, agent: str) -> list[dict]:
    """The agent's evaluations, newest first: when, the mean, the tasks' scores (no reports)."""
    folder = _folder(settings) / RESULTS
    rows = []
    for path in sorted(folder.glob(f"{_safe(agent)}-*.json"), reverse=True) if folder.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows.append({"started_at": data.get("started_at"), "mean": data.get("mean"), "models": data.get("models"),
                     "seconds": data.get("seconds"),
                     "tasks": [{"name": t.get("name"), "score": t.get("score"), "status": t.get("status")}
                               for t in data.get("tasks") or []]})
    return rows


def start(services: ToolTurn, agent: str, user_id: str | None) -> str:
    """The evaluation in the background (the set and the agent checked first): its job id."""
    agent = _safe(agent)
    load_set(services.settings, agent)
    _definition(services, agent)
    job = secrets.token_urlsafe(9)
    _jobs[job] = {"agent": agent, "state": "running", "done": 0, "total": 0, "current": "", "result": None,
                  "error": ""}

    async def work() -> None:
        try:
            _jobs[job]["result"] = await run(services, agent, user_id, _jobs[job])
            _jobs[job]["state"] = "finished"
        except Exception as exc:                              # noqa: BLE001 - shown in the job's state
            _jobs[job].update(state="failed", error=f"{type(exc).__name__}: {exc}"[:300])

    task = asyncio.get_running_loop().create_task(work())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job


def state(job: str) -> dict | None:
    return _jobs.get(job)


async def settled() -> None:
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


__all__ = ["history", "load_set", "run", "settled", "start", "state"]
