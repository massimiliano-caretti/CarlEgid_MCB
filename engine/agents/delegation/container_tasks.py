"""
Container tasks (T46): a coding task run in N parallel isolated copies of the project, in a reusable environment of
the project (engine/sandbox/environments), as ONE background run of the chat (delegation/background.py: listed among
the chat's background tasks, stopped from there, its end wakes the idle chat with the comparison card).

  best of N    `attempts` copies of the same task, each with its own approach hint and sampling (an Arena record:
               ranked, the owner applies one from the card, with a restore point; arena(action='apply') does the same)
  sub-tasks    `tasks`: one copy per independent sub-task, one isolated-work card each (applied separately)

Each copy is a git worktree (or a filtered copy) of the project, worked on by a coder sub-agent whose every
sandboxed run (tests, commands, scripts) runs in the environment: services.sandbox_environment is read by plan_for
(engine/sandbox/core/plan.py), so the container (or bubblewrap) the run gets has the environment's image or cached
folder, variables, secrets, network policy and resources. The setup runs once before the copies (cached by its key).

One GPU (engine/llm/residency): the copies share the chat's model. Their model calls go ONE AT A TIME through
QueuedModels (Ollama would otherwise split the one GPU between them, and the chat's turn still comes first: the run
waits between its steps while a chat turn holds the model, delegation/background.py); their tool steps (tests,
builds, installs in the containers) run in parallel. Stop (the background task's stop) cancels the run: every
running container is removed by its label (sandbox/core/runner.py) and every copy is dropped (arena_runner).
"""

from __future__ import annotations

import asyncio
import copy
import functools
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.specialists.arena_runner.worktrees import IsolatedServices
from engine.core.service_views import SettingsView, TurnServices

logger = logging.getLogger(__name__)

MAX_COPIES = 4
MODEL_SLOTS = 1                          # model calls of the copies at the same time (one GPU)
SECRET_PREFIX = "environment_"           # data/secrets/environment_<NAME> (mode 600)
SETUP_RUNNER = None                      # the setup's CommandRunner (None = real processes; tests put a fake one)


# --------------------------------------------------------------------------- #
# Secrets by name (the secret store), resolved when the task starts
# --------------------------------------------------------------------------- #

def secret_store(services: SettingsView, name: str):
    from engine.integrations.channels.common import SecretStore

    return SecretStore(Path(services.settings.paths.data_dir) / "secrets", f"{SECRET_PREFIX}{name}", "")


def resolve_secrets(services: SettingsView, spec: Any) -> dict[str, str]:
    """The values of the environment's secrets (in memory only); EnvironmentUnusable naming the first missing one."""
    from engine.core.i18n import msg
    from engine.sandbox.environments.spec import EnvironmentUnusable

    values = {}
    for name in spec.secrets:
        value = secret_store(services, name).token()
        if not value:
            raise EnvironmentUnusable(msg("Environment {name}: the secret {variable} is not in the secret store (Code "
                                       "project > Environments)", name=spec.name, variable=name))
        values[name] = value
    return values


def isolation_problem(spec: Any, agent: Any) -> str:
    """Why the environment cannot run isolated here ("" = it can): detected, never installed."""
    from engine.sandbox.core import detection
    from engine.sandbox.environments.setup import container_engine
    from engine.sandbox.environments.spec import EnvironmentUnusable

    if spec.uses_container:
        try:
            container_engine(agent)
        except EnvironmentUnusable as exc:
            return str(exc)
        return ""
    if detection.bwrap_works():
        return ""
    hint = detection.install_hint() or "bubblewrap"
    return (f"bubblewrap cannot isolate commands on this computer, so the environment {spec.name} cannot run. Install "
            f"it ({hint}) or use a container image as base.")


# --------------------------------------------------------------------------- #
# The copies' view of the services: the environment, the queued model
# --------------------------------------------------------------------------- #

class QueuedModels:
    """The model client of the copies: one call at a time across them (streams hold the slot until they end)."""

    def __init__(self, base: Any, slots: int = MODEL_SLOTS):
        self._base = base
        self._slots = asyncio.Semaphore(max(1, slots))
        self.waiting = 0

        @functools.wraps(base.chat_stream)
        def chat_stream(*args, **kwargs):
            async def queued():
                self.waiting += 1
                async with self._slots:
                    self.waiting -= 1
                    async for chunk in base.chat_stream(*args, **kwargs):
                        yield chunk
            return queued()

        @functools.wraps(base.chat)
        async def chat(*args, **kwargs):
            self.waiting += 1
            async with self._slots:
                self.waiting -= 1
                return await base.chat(*args, **kwargs)

        self.chat_stream, self.chat = chat_stream, chat

    def __getattr__(self, name: str) -> Any:
        return getattr(self.__dict__["_base"], name)


class EnvironmentServices(IsolatedServices):
    """The services of a copy: everything shared except the restore points, the environment of its runs and the
    queued model client."""

    def __init__(self, base: TurnServices, environment: Any, models: QueuedModels):
        super().__init__(base)
        self.sandbox_environment = environment
        self.ollama = models


# --------------------------------------------------------------------------- #
# The outcome of the run (what the background registry reports)
# --------------------------------------------------------------------------- #

@dataclass
class ContainerOutcome:
    agent: str
    report: str                           # one line (the wake note): what is ready and how to apply it
    text: str = ""                        # the full text of the report file
    status: str = "finished"
    cards: list[dict] = field(default_factory=list)
    run_id: str = ""
    question: str = ""

    def text_for_model(self, resumable: bool = False) -> str:
        return self.text or self.report


def _label(spec: Any, setup: Any) -> str:
    where = f"container {setup.image}" if setup.image else "host sandbox (bubblewrap)"
    return f"environment {spec.name}, {where}, network {spec.network}{', setup cached' if setup.cached else ''}"


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

async def _run_copies(context: Any, records: list, run_args: list[dict]) -> None:
    """Every copy at once (their model calls queue in QueuedModels); a failed copy never stops the others."""
    from engine.agents.specialists.arena_runner import running

    async def one(record, attempt, extra: dict) -> None:
        try:
            await running.run_attempt(context, record, attempt, **extra)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                 # e.g. the copy could not be created
            logger.exception("Container task copy %s not run", attempt.number)
            attempt.status, attempt.error = "failed", f"{type(exc).__name__}: {exc}"[:500]

    pairs = [(record, attempt) for record in records for attempt in record.attempts]
    await asyncio.gather(*(one(record, attempt, extra) for (record, attempt), extra in zip(pairs, run_args)))


def _records(store: Any, context: Any, task: str, attempts: int, subtasks: list[str], agent: str) -> tuple[list, list]:
    """(records, the run_attempt arguments of every copy in order): one Arena record of N attempts (best of N), or
    one isolated-work record per sub-task."""
    from engine.agents.specialists.arena_runner.common import APPROACH_HINTS, ATTEMPT_TEMPERATURES
    from engine.coding.strategies.arena import AttemptResult

    conversation, project = context.conversation_id, context.project_root
    if subtasks:
        records = [store.create(conversation, project, text, kind="delegate", agent=agent) for text in subtasks]
        for record in records:
            record.attempts = [AttemptResult(1)]
        return records, [{"judge": False} for _ in records]
    several = attempts > 1
    record = store.create(conversation, project, task, kind="arena" if several else "delegate", agent=agent)
    record.attempts = [AttemptResult(n, hint=APPROACH_HINTS[(n - 1) % len(APPROACH_HINTS)] if several else "")
                       for n in range(1, attempts + 1)]
    run_args = [{"options": {"temperature": ATTEMPT_TEMPERATURES[(n - 1) % len(ATTEMPT_TEMPERATURES)],
                             "seed": 4000 + n} if several else {}, "judge": several} for n in range(1, attempts + 1)]
    return [record], run_args


def _outcome(agent: str, spec: Any, setup: Any, records: list, subtasks: list[str], limit: int) -> ContainerOutcome:
    """The report: one line for the wake note (the arena ids and how to apply), the comparison for the report file."""
    from engine.agents.specialists.arena_runner import arena_summary, describe_attempt
    from engine.coding.strategies.arena import STATUS_READY, arena_card

    ready = [record for record in records if record.status == STATUS_READY]
    if not subtasks:
        record = records[0]
        body = arena_summary(record, limit) if record.kind == "arena" else describe_attempt(record.attempts[0], limit // 2)
        count = len(record.attempts)
        line = f"arena {record.id}: {count} cop{'ies' if count > 1 else 'y'} " + (
            (f"ready{f'; automatic pick: attempt {record.auto_pick}' if record.auto_pick else ''}. Apply one with "
             f"arena(action='apply', arena_id='{record.id}', attempt=N) when the user chooses") if ready
            else "with no change")
    else:
        body = "\n\n".join(f"### Sub-task {index}: {record.task}\n(arena id {record.id})\n"
                           + describe_attempt(record.attempts[0], limit // (2 * len(records)))
                           for index, record in enumerate(records, 1))
        line = (f"{len(ready)} of {len(records)} sub-tasks ready (arena ids "
                f"{', '.join(record.id for record in records)}); each applies on its own with arena(action='apply', "
                "arena_id=..., attempt=1)" + ("; arena(action='merge') merges them all one at a time, conflicts "
                                              "resolved keeping both" if len(ready) > 1 else ""))
    text = f"Container task ({_label(spec, setup)}): {line}.\n\n{body}"
    return ContainerOutcome(agent, line, text, status="finished" if ready else "error",
                            cards=[arena_card(record) for record in ready])


async def run_container_task(context: Any, spec: Any, secrets: dict[str, str], task: str, attempts: int,
                             subtasks: list[str], agent: str = "coder") -> ContainerOutcome:
    """The setup (cached), then the copies in parallel, scored; the records ready to compare and apply."""
    from engine.agents.specialists.arena_runner import running
    from engine.agents.specialists.arena_runner.worktrees import worktree_manager
    from engine.coding.strategies.arena import STATUS_FAILED, STATUS_READY, arena_store, score_attempt
    from engine.sandbox.environments.runtime import RunEnvironment
    from engine.sandbox.environments.setup import ensure_setup, read_log

    services: TurnServices = context.services
    settings = services.settings
    store, manager = arena_store(services), worktree_manager(services)       # on the engine's services, shared
    setup = await ensure_setup(spec, context.project_root, agent=settings.agent,
                               log_dir=Path(settings.paths.data_dir) / "environments" / "logs", runner=SETUP_RUNNER)
    if not setup.ok:
        tail = read_log(setup.log, 1500) if setup.log else ""
        return ContainerOutcome(agent, f"setup of environment {spec.name} failed: {setup.detail}",
                                f"The setup of environment {spec.name} failed: {setup.detail}. Nothing ran.\n\nLast "
                                f"lines of its log:\n{tail}", status="error")
    environment = RunEnvironment(spec, image=setup.image, engine=setup.engine, cache=setup.cache, secrets=secrets)
    own = copy.copy(context)
    own.services = EnvironmentServices(services, environment, QueuedModels(services.ollama))
    records, run_args = _records(store, context, task, attempts, subtasks, agent)
    for record in records:
        manager.activate(record.id)
        store.save(record)
    try:
        await _run_copies(own, records, run_args)
        for record in records:
            tests_available = record.tests_available()
            for attempt in record.attempts:
                attempt.score = score_attempt(attempt, tests_available)
            if record.kind == "arena":
                await running.verify_and_pick(own, record, cross_tests=bool(getattr(settings.agent, "arena_cross_tests", True)))
            record.status = STATUS_READY if any(a.changes for a in record.attempts) else STATUS_FAILED
            record.message = "" if record.status == STATUS_READY else "no copy changed any file"
            store.save(record)
    except asyncio.CancelledError:
        for record in records:
            record.status, record.message = STATUS_FAILED, "stopped"
            store.save(record)
        raise
    finally:
        for record in records:
            await manager.remove_group(record.id)
    limit = int(getattr(settings.agent, "max_tool_output_chars", 12000) or 12000)
    return _outcome(agent, spec, setup, records, subtasks, limit)
