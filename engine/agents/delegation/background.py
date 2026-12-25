"""
Background sub-agents (delegate_task background=true), like Claude Code's background agents: the run starts as a
background task of the chat (engine/agents/runs/background_registry.py, kind "agent", label "<agent>: <task>",
command = its run id, output = its report file <workspace>/<chat>/.subagents/runs/<run>.md) and the tool answers at
once, so the main turn goes on. When the run ends its report reaches the model once:

  - the chat's turn is still running: a step note at its next step boundary (TurnNoticesMixin, like a background
    shell exit; agent.background_exit_notes);
  - the turn is over: engine/agents/chat/background_wake.py wakes the idle chat on the same one-line note.

One GPU (engine/llm/residency): at most agent.background_agents_max runs work at once, the others queue; a run waits
before its first step and between its steps while a chat turn runs on its model (the chat comes first and keeps its
prompt cache; a second Ollama slot lets it run beside), and a run on another model waits while a chat turn runs
unless that model is loaded or fits beside the chat's (never evicting the chat's model mid-turn). A step already
sent finishes: the loop pauses between steps, never inside one.

A background run streams nothing to the turn that started it (it may run after that turn ended) and is not listed
among that turn's running sub-agents: a permission it needs that no grant covers is refused at once, and its report
names the tools refused. A fork (fork=true, delegation/fork.py) runs in the background the same way. The plan mode
allows only the read-only explorer; a sub-agent cannot start background runs. Stopped through the registry (POST
/api/chat/{id}/background-tasks/{task}/stop): the run's task is cancelled, nothing is reported.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.agents.delegation import unattended
from engine.agents.delegation.progress import folder_of
from engine.agents.runs.background_registry import KIND_AGENT, BackgroundTask
from engine.core.ids import new_id
from engine.core.service_views import BackgroundWork, ModelAccess, PermissionsSandbox, SettingsView

logger = logging.getLogger(__name__)

POLL_S = 1.0                          # how often a waiting run looks at the GPU again
SUMMARY_CHARS = 240
RUNS_FOLDER = "runs"                  # <workspace>/<chat>/.subagents/runs: reports (and resumable runs, run_records.py)
EXPLORER = "explorer"
STARTED = ("Started {run} ({agent}) in the background. You will be told when it finishes: continue with other work, "
           "do not wait for it or check on it. To add to its task while it works: delegate_task with "
           "continue=\"{run}\".")


# --------------------------------------------------------------------------- #
# The note for the model and the report file
# --------------------------------------------------------------------------- #

def agent_line(task: BackgroundTask) -> str:
    """One finished background run: label, run id, state, its report in one line, the report file."""
    state = "finished" if task.exit_code == 0 else "failed"
    report = f"; full report: {task.output_path}" if task.output_path else ""
    return (f"[Background agent finished] '{task.label}' (run {task.command}): {state}; "
            f"{task.summary or '(no report)'}{report}")


def summary_of(outcome: Any) -> str:
    """The report in one line (a question the run asked comes first)."""
    question = str(getattr(outcome, "question", "") or "")
    text = " ".join(str(getattr(outcome, "report", "") or "").split())
    text = f"it asks: {question} | {text}" if question else text
    return text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS - 3] + "..."


def runs_folder(services: SettingsView, conversation_id: str) -> Path | None:
    workspace = getattr(getattr(getattr(services, "settings", None), "paths", None), "workspace_dir", None)
    folder = folder_of(workspace, conversation_id) if workspace else None
    return folder / RUNS_FOLDER if folder is not None else None


def write_report(path: Path | None, text: str) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:                       # the note still carries the summary
        logger.warning("Background run report not written (%s): %s", path, exc)


# --------------------------------------------------------------------------- #
# The GPU comes to the chat first (residency policy)
# --------------------------------------------------------------------------- #

async def model_free(residency: Any, model_name: str) -> bool:
    """A background run may send a step on `model_name` now."""
    if residency is None or not getattr(residency, "enabled", True) or not model_name:
        return True
    try:
        if residency.chat_turn_running(model_name):
            return bool(residency.second_slot_available())       # Ollama serves the run beside the turn
        if getattr(residency, "turn_active", False):              # a turn on another model: no eviction mid-turn
            return await residency.is_resident(model_name) or await residency.fits_alongside(model_name)
    except Exception as exc:                     # unknown: the run goes on (it never waits forever on an error)
        logger.debug("Background run: the GPU state is not known: %s", exc)
    return True


def second_slot(residency: Any) -> bool | None:
    """residency.second_slot_available() for the log (None = not known)."""
    try:
        return bool(residency.second_slot_available()) if residency is not None else None
    except Exception:
        return None


async def wait_for_model(services: ModelAccess, model_name: str, run_id: str = "") -> float:
    """
    Waits until the run may use its model; the seconds it waited. A wait before a later step (or before a workflow's
    sub-agent call) is logged with the second slot's state (P3-20: what a background run pays for one Ollama slot);
    the wait before a run's first step is logged by the run itself (run_id given), once.
    """
    started = time.monotonic()
    residency = getattr(services, "residency", None)
    while not await model_free(residency, model_name):
        await asyncio.sleep(POLL_S)
    waited = time.monotonic() - started
    if waited >= POLL_S and not run_id:
        logger.info("Background run on %s waited %.0f s before a step for the chat's turn (second Ollama slot: %s)",
                    model_name, waited, second_slot(residency))
    return waited


# --------------------------------------------------------------------------- #
# The run's own context: nothing streamed, its own delegation state
# --------------------------------------------------------------------------- #

def quiet_emit(services: PermissionsSandbox, refused: list[str]) -> Callable[[Any], Awaitable[None]]:
    """Events go nowhere; a permission request is refused at once (nobody can answer it)."""

    async def emit(event: Any) -> None:
        if getattr(event, "type", "") == "permission_request":
            refused.append(str(event.data.get("tool") or "?"))
            services.permissions.refuse_unanswerable(str(event.data.get("request_id") or ""))

    return emit


def detached(context: Any, run_id: str, refused: list[str]) -> Any:
    """A copy of the turn's context for a run that outlives the turn (no stream, no turn time budget)."""
    own = copy.copy(context)
    own.emit = quiet_emit(context.services, refused)
    own.user_updates = None
    own.interactive = False
    unattended.mark(own)                         # nobody answers a question here (delegation/unattended.py)
    own.run_id_hint = run_id                     # specialist_runner names the run with it
    turn = getattr(context, "delegation", None)
    if turn is not None:
        state = copy.copy(turn)                  # same request, brief and run-id counter
        state.started, state.must_answer, state.chat_turn, state.recorder = time.monotonic(), False, False, None
        state.model_waits, state.outlives_turn = None, True
        state.outcomes, state._runs, state._waiting = [], OrderedDict(), {}
        own.delegation = state
    own.step_gate = lambda model_name: wait_for_model(context.services, model_name)
    return own


# --------------------------------------------------------------------------- #
# The runs
# --------------------------------------------------------------------------- #

class BackgroundAgents:
    def __init__(self, services: BackgroundWork):
        self._services = services
        self._runs: dict[str, asyncio.Task] = {}          # registry task id -> the run's asyncio task
        self._slots: asyncio.Semaphore | None = None

    def limit(self) -> int:
        return max(1, int(getattr(self._services.settings.agent, "background_agents_max", 2) or 1))

    def slots(self) -> asyncio.Semaphore:
        """The agent.background_agents_max slots, shared by these runs and the agent steps of workflows."""
        if self._slots is None:
            self._slots = asyncio.Semaphore(self.limit())
        return self._slots

    def running(self) -> int:
        """Runs started and not ended (working or queued)."""
        return sum(1 for run in self._runs.values() if not run.done())

    @staticmethod
    def refusal(agent: str, context: Any) -> str:
        """Why this run cannot go to the background ("" = it can)."""
        if getattr(context, "delegation_depth", 0):
            return "only the main agent can start background agents"
        if getattr(context, "plan_mode", False) and agent != EXPLORER:
            return "a read-only / plan-mode turn can run only the explorer in the background"
        return ""

    async def start(self, agent: str, task: str, context: Any,
                    work: Callable[[Any], Awaitable[Any]] | None = None, label: str = "") -> tuple[str, BackgroundTask]:
        """Registers and starts the run; (run id, its background task). work(own context) -> SpecialistOutcome."""
        from engine.agents.runs.agent_runs import short_task

        turn = getattr(context, "delegation", None)
        run_id = turn.new_run_id(agent) if turn is not None else f"{agent}-{new_id()[:6]}"
        folder = runs_folder(self._services, context.conversation_id)
        report = folder / f"{run_id}.md" if folder is not None else None
        refused: list[str] = []
        own = detached(context, run_id, refused)
        if work is None:
            from engine.agents.specialists.specialist_runner import run_specialist_outcome

            async def work(run_context):
                return await run_specialist_outcome(agent, task, run_context, accept=True)
        holder: dict[str, BackgroundTask] = {}
        from engine.agents.delegation import inbox
        mailbox = inbox.register(context, run_id, agent)     # it takes messages from now, queued or at work

        async def run() -> int:
            from engine.agents.runs import agent_runs

            from engine.llm.residency import model_waits

            agent_runs.install_background(context.conversation_id, context.user_id)   # outlives the turn: map only
            model_waits.install(None)            # no turn budget here: its waits are not the chat turn's
            async with self.slots():             # queued beyond agent.background_agents_max
                waited = await wait_for_model(self._services, context.model_name, run_id)
                logger.info("Background run %s starts on %s after %.0f s of wait (second Ollama slot: %s)", run_id,
                            context.model_name, waited, second_slot(getattr(self._services, "residency", None)))
                try:
                    outcome = await work(own)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:         # the chat is told it failed, never the engine
                    logger.warning("Background run %s failed: %s", run_id, exc)
                    holder["task"].summary = f"error {type(exc).__name__}: {exc}"[:SUMMARY_CHARS]
                    return 1
            return self._finished(holder["task"], outcome, report, refused, inbox.release(mailbox))

        job = asyncio.get_running_loop().create_task(run(), name=f"background-agent-{run_id}")

        async def wait() -> int:
            return await job

        async def stop() -> bool:
            if job.done():
                return False
            job.cancel()
            return True

        entry = self._services.background_tasks.register(
            context.conversation_id, KIND_AGENT, label or f"{agent}: {short_task(task)}", command=run_id,
            output_path=report or "", user_id=context.user_id, restricted=bool(getattr(context, "restricted", False)),
            wait=wait, stop=stop)
        holder["task"] = entry
        self._runs[entry.id] = job
        job.add_done_callback(lambda _: self._runs.pop(entry.id, None))
        job.add_done_callback(lambda _: inbox.release(mailbox))   # stopped or failed too: it takes no more messages
        recorder = getattr(turn, "recorder", None)
        if recorder is not None:                 # the run page of the turn that started it
            recorder.decision("background_agent", f"{run_id} started in the background", agent=agent, run=run_id)
        return run_id, entry

    def _finished(self, entry: BackgroundTask, outcome: Any, report: Path | None, refused: list[str],
                  leftover: str = "") -> int:
        from engine.agents.delegation.options import resume_enabled
        from engine.agents.delegation.outcome import ERROR, NO_MODEL

        resumable = resume_enabled(self._services.settings) and bool(getattr(outcome, "run_id", ""))
        text = outcome.text_for_model(resumable) if hasattr(outcome, "text_for_model") else str(outcome)
        if refused:
            text += "\n\nPermissions refused (nobody could answer them in the background): " + ", ".join(refused)
        text += leftover                         # a message that came after its last step (delegation/inbox.py)
        write_report(report, text)
        entry.cards = [dict(card) for card in getattr(outcome, "cards", None) or []]   # a container task's comparison
        entry.summary = summary_of(outcome) + (f" (permissions refused: {', '.join(refused)})" if refused else "")
        return 1 if getattr(outcome, "status", "") in (ERROR, NO_MODEL) else 0

    def cancel(self) -> None:
        """Engine shutdown: the runs stop (nothing is reported)."""
        for job in list(self._runs.values()):
            job.cancel()


def controller(services: BackgroundWork) -> BackgroundAgents:
    """The engine's background runs (created by the chat runner; on first use elsewhere, e.g. a direct tool call)."""
    agents = getattr(services, "background_agents", None)
    if agents is None:
        agents = services.background_agents = BackgroundAgents(services)
    return agents
