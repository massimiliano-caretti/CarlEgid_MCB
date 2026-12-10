"""
The real work of a project's tasks (the coordinator's Executor): each attempt is a sub-agent of the project's chat,
on the machinery every background sub-agent uses, with at most the project's permissions.

  context      the project's chat, rebuilt as a resumed workflow rebuilds its chat (workflows/starter.context_of),
               copied for a run that outlives any turn (delegation/background.detached): every tool call goes
               through the chat's permission policy and a permission nobody can answer is refused at once
  ceiling      the task's tools narrowed by the project's (ToolContext.allowed_tools, refused at every call); a
               read-only project runs every role in plan mode; the tools that act outside the copy (push, commit,
               installs, nested delegation: arena_runner ISOLATED_EXCLUDED_TOOLS) are never offered
  isolation    with a code folder, every task works in its own worktree of it (the Arena's), holding the changes of
               the tasks it waits for; its own changes are collected for the integrated patch (integration.py)
  generation   the model work holds the project's generation gate, a background slot and waits while a chat turn
               holds the model; the tests the engine runs for a tester task run after it, outside the gate
  roles        a registry agent runs by its name (run_specialist_outcome); the team fallbacks: explorer (read-only),
               coder (implementer, tester), the team's independent reviewer (reviewer) over the earlier tasks' diff
  tokens       counted from the sub-agents' own records (the agents map's figures), never estimated
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.projects import integration
from engine.agents.projects.handoff import RESULT_FENCE, Evidence, TaskBrief
from engine.agents.projects.model import READ_ONLY, Project
from engine.agents.projects.roles import REVIEWER, TESTER, Execution, TaskRun

if TYPE_CHECKING:
    from engine.core.service_views import AgentJobs, ToolTurn

logger = logging.getLogger(__name__)

PREFIX = "project"


class TokenMeter:
    """The send() of the attempt's own agents registry: the tokens of every sub-agent that ended."""

    def __init__(self):
        self.tokens = 0

    def __call__(self, event: Any) -> None:
        for entry in (getattr(event, "data", None) or {}).get("done") or []:
            self.tokens += int(entry.get("tokens") or 0)


def context_for(services: "ToolTurn", project: Project):
    """The project's chat as a ToolContext (None when the chat is gone)."""
    from engine.agents.workflows import state as run_state
    from engine.agents.workflows.starter import context_of

    conversation = services.conversations.get_conversation(project.conversation_id)
    if not conversation:
        return None
    facts = {"model": project.model or conversation.get("model") or "", "project_root": project.folder,
             "user_id": project.user_id, "effort": "normal", "language": ""}
    state = run_state.RunState(f"{PREFIX}-{project.id[:8]}", "project", conversation_id=project.conversation_id,
                               context=facts)
    return context_of(services, conversation, state)


def result_block(status: str, summary: str, evidence: list[dict], blockers: list[str] | None = None) -> str:
    data = {"status": status, "summary": summary, "evidence": evidence, "blockers": blockers or []}
    return f"```{RESULT_FENCE}\n{json.dumps(data, ensure_ascii=False)}\n```"


class AgentWorkers:
    def __init__(self, context: Any):
        self.context = context
        self.services: "AgentJobs" = context.services

    def known(self, name: str) -> bool:
        from engine.tools.orchestration.delegation import kind_known

        return kind_known(name, self.context)

    def _own(self, run: TaskRun, refused: list[str]) -> Any:
        from engine.agents.delegation.background import detached

        own = detached(self.context, run.run_id or run.task.id, refused)
        tools = run.project.permissions.narrow(run.task.tools)
        own.allowed_tools = tuple(tools) if tools else None
        own.plan_mode = run.project.permissions.mode == READ_ONLY
        return own

    async def __call__(self, brief: TaskBrief, run: TaskRun) -> Execution:
        from engine.agents.runs import agent_runs

        meter = TokenMeter()
        agent_runs.install(agent_runs.AgentRegistry(meter, conversation_id=self.context.conversation_id,
                                                    user_id=self.context.user_id, background=True))
        refused: list[str] = []
        own = self._own(run, refused)
        isolated = bool(run.project.folder) and run.task.seq > 0 and not own.plan_mode
        manager, worktree, started = None, None, time.monotonic()
        try:
            if isolated:
                manager, worktree = await self._worktree(run, own)
            if run.assignment.team_role == REVIEWER:
                execution = await self._review(own, brief, run, worktree)
            else:
                execution = await self._specialist(own, brief, run, worktree)
            if worktree is not None:
                execution.changes, _ = await asyncio.to_thread(manager.collect_changes, worktree)
                if run.assignment.team_role == TESTER and execution.ok:      # outside the gate
                    execution.evidence += await self._tests(own, worktree)
        finally:
            if worktree is not None:
                await manager.remove(worktree)
            agent_runs.install(None)
        execution.seconds = round(time.monotonic() - started, 1)
        execution.tokens = meter.tokens
        if refused:
            execution.evidence.append(Evidence("note", "permissions refused: " + ", ".join(sorted(set(refused)))))
        return execution

    async def _worktree(self, run: TaskRun, own: Any):
        """The task's worktree, holding the done changes of the tasks it waits for."""
        from engine.agents.specialists.arena_runner import worktree_manager, write_changes

        record = integration.record_of(self.services, run.project, create=True)
        manager = worktree_manager(self.services)
        manager.activate(record.id)
        worktree = await manager.create(Path(run.project.folder), record.id, run.task.seq, context=own)
        earlier = [task for task in run.earlier if task.status == "done"]
        seen = {task.id: [other.id for other in earlier] for task in earlier}
        prior, _ = integration.combine(self.services, run.project, earlier, seen)
        if prior:
            await asyncio.to_thread(write_changes, worktree.path, prior)
            await asyncio.to_thread(manager.rebaseline, worktree)
        return manager, worktree

    async def _specialist(self, own: Any, brief: TaskBrief, run: TaskRun, worktree: Any) -> Execution:
        from engine.agents.delegation.background import controller, wait_for_model
        from engine.agents.delegation.outcome import FINISHED, STATUS_TEXT
        from engine.agents.specialists import specialist_runner
        from engine.agents.specialists.arena_runner import ISOLATED_EXCLUDED_TOOLS, IsolatedServices, isolated_task

        text, isolation = brief.render(), None
        if worktree is not None:
            text = isolated_task(text, worktree, "")
            isolation = specialist_runner.IsolatedRun(
                project_root=worktree.path, services=IsolatedServices(self.services),  # type: ignore[arg-type]
                label=f"{run.task.id}: {run.task.role}", excluded_tools=ISOLATED_EXCLUDED_TOOLS | {"team_task"},
                kind="project")
        async def generate(name: str, task: str, context: Any) -> Any:
            async with run.gate.generation():
                async with controller(self.services).slots():
                    await wait_for_model(self.services, own.model_name)
                    return await specialist_runner.run_specialist_outcome(name, task, context, isolation)

        from engine.agents.roles import registry

        if registry.get(run.assignment.agent) is not None:      # a PC-7.3 role: its facts, contract and snapshot
            return await self._role(own, brief, run, worktree, generate)
        outcome = await generate(run.assignment.agent, text, own)
        ok = outcome.status == FINISHED
        return Execution(text=outcome.report or "", ok=ok, run_id=outcome.run_id, steps=outcome.steps,
                         tool_calls=outcome.tool_calls,
                         error="" if ok else STATUS_TEXT.get(outcome.status, outcome.status))

    async def _role(self, own: Any, brief: TaskBrief, run: TaskRun, worktree: Any, generate: Any) -> Execution:
        """run_role (engine/agents/roles/runner.py) in the task's tree; its checked RoleResult goes back as the
        answer's result block, so the coordinator reads exactly what the role's contract kept."""
        from engine.agents.delegation.outcome import FINISHED, STATUS_TEXT
        from engine.agents.roles.runner import run_role
        from engine.agents.specialists.arena_runner import isolated_task

        outcomes: list[Any] = []

        async def role_run(name: str, task: str, context: Any) -> str:
            outcome = await generate(name, isolated_task(task, worktree, "") if worktree is not None else task,
                                     context)
            outcomes.append(outcome)
            return outcome.report or ""

        context = copy.copy(own)
        if worktree is not None:
            context.project_root = worktree.path
        result = await run_role(run.assignment.agent, brief, context, run=role_run)
        outcome = outcomes[-1] if outcomes else None
        ok = outcome is not None and outcome.status == FINISHED
        text = f"```{RESULT_FENCE}\n{json.dumps(result.to_dict(), ensure_ascii=False)}\n```"
        return Execution(text=text, ok=ok, run_id=getattr(outcome, "run_id", ""), steps=getattr(outcome, "steps", 0),
                         tool_calls=getattr(outcome, "tool_calls", 0),
                         error="" if ok else STATUS_TEXT.get(getattr(outcome, "status", ""), "the role did not run"))

    async def _tests(self, own: Any, worktree: Any) -> list[Evidence]:
        from engine.agents.specialists.team_mode import TeamRoles

        tests = await TeamRoles().verify(own, worktree, "", "")
        if tests is None:
            return [Evidence("note", "no tests recognised in the project")]
        return [Evidence("test", f"{tests.get('passed', 0)} passed, {tests.get('failed', 0)} failed, "
                                 f"{tests.get('errors', 0)} errors (run by CarlEgid in the task's worktree)")]

    async def _review(self, own: Any, brief: TaskBrief, run: TaskRun, worktree: Any) -> Execution:
        """The team's independent reviewer over the earlier tasks' diff; its verdict as the role's result block."""
        from engine.agents.specialists.team_mode import TeamRoles, confirmed_high
        from engine.coding.strategies.arena import changes_diff

        earlier = [task for task in run.earlier if task.status == "done"]
        seen = {task.id: [other.id for other in earlier] for task in earlier}
        changes, _ = integration.combine(self.services, run.project, earlier, seen)
        if not changes or worktree is None:
            return Execution(text=result_block("blocked", "nothing to review: the earlier tasks changed no file",
                                               [], ["no diff to review"]))
        async with run.gate.generation():
            findings = list(await TeamRoles().review(own, brief.goal, changes_diff(changes), None, worktree) or [])
        high = confirmed_high(findings)
        evidence = [{"kind": "note", "text": f"[{getattr(f, 'severity', '')}] {getattr(f, 'message', '')} "
                                             f"({getattr(f, 'evidence', '')})"} for f in findings[:12]]
        evidence.append({"kind": "note", "text": f"reviewed {len(changes)} changed file(s): {len(findings)} "
                                                 f"finding(s), {len(high)} confirmed high"})
        summary = f"{len(findings)} finding(s), {len(high)} confirmed high"
        return Execution(text=result_block("blocked" if high else "done", summary, evidence,
                                           [f"confirmed high finding: {getattr(f, 'message', '')}" for f in high]))


def executor_for(services: "ToolTurn", project: Project) -> AgentWorkers | None:
    context = context_for(services, project)
    return AgentWorkers(context) if context is not None else None


__all__ = ["AgentWorkers", "TokenMeter", "context_for", "executor_for", "result_block"]
