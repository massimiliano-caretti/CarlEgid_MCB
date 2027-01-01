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
               holds the model (that time is the task's waiting time, usage.py, never its working seconds); the tests
               the engine runs for a tester task run after it, outside the gate
  roles        a PC-7.3 role (engine/agents/roles) runs through run_role: its facts, its artefact contract, its verdict
               bound to the snapshot; another registry agent runs by its name (run_specialist_outcome); the team
               fallbacks: explorer (read-only), coder (implementer, tester)
  reviewer     a reviewer task runs the reviewer role (run_role "reviewer", or the PC-7.3 role of its own name, e.g.
               release-reviewer) with the earlier tasks' combined diff as facts; its findings are then re-checked by
               code (review_check.py, finding_check: a cited file, line or quoted code that is not there is refuted)
  tokens       counted from the sub-agents' own records (the agents registry the coordinator installs for the attempt,
               usage.attempt; one of its own when it runs alone), never estimated
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from pathlib import Path
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable

from engine.agents.projects import base, integration, perimeter, usage
from engine.agents.projects.handoff import RESULT_FENCE, Evidence, RoleResult, TaskBrief
from engine.agents.projects.model import Project
from engine.agents.projects.roles import REVIEWER, TESTER, Execution, TaskRun
from engine.agents.projects.usage import TokenMeter

if TYPE_CHECKING:
    from engine.core.service_views import AgentJobs, ToolTurn

logger = logging.getLogger(__name__)

PREFIX = "project"
REVIEW_ROLE = "reviewer"
DIFF_FACT_CHARS = 60_000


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
        layers = perimeter.rules(getattr(self.context, "allowed_tools", None), run.project, run.task)
        own.allowed_tools = perimeter.listing(layers)          # () = no tool at all, never "every tool"
        own.tool_rules = layers                                # each call checked, the refusing rule named
        own.plan_mode = bool(perimeter.plan_mode(bool(getattr(self.context, "plan_mode", False)), run.project))
        if run.project.permissions.remote_model == perimeter.OFF:     # the remote gate refuses any remote request
            own.local_only_rule = "the project's rule permissions.remote_model: off"
        return own

    async def __call__(self, brief: TaskBrief, run: TaskRun) -> Execution:
        from engine.agents.runs import agent_runs

        meter = None
        if agent_runs.current() is None:          # run alone (not by the coordinator, which meters the attempt)
            meter = TokenMeter()
            agent_runs.install(agent_runs.AgentRegistry(meter, conversation_id=self.context.conversation_id,
                                                        user_id=self.context.user_id, background=True))
        refused: list[str] = []
        own = self._own(run, refused)
        far = perimeter.remote_refusal(self.services, run.project, getattr(own, "model_name", "") or run.project.model)
        if far:                                  # nothing sent: blocked before it starts, the rule named
            if meter is not None:
                agent_runs.install(None)
            return Execution(text=result_block("blocked", f"Not run: {far}", [], [perimeter.BLOCKER + far]), ok=True)
        isolated = bool(run.project.folder) and run.task.seq > 0 and not own.plan_mode
        manager, worktree, prior, started = None, None, [], time.monotonic()
        try:
            if isolated:
                prior, clashes = integration.given_to(self.services, run.project, run.earlier)
                if clashes:                      # which of the two is right is not this task's to guess
                    why = integration.clash_line(clashes)
                    return Execution(text=result_block("blocked", why, [], [integration.CLASH + why]))
                manager, worktree = await self._worktree(run, own, prior)
            if self.reviews(run):
                execution = await self._review(own, brief, run, worktree, prior)
            else:
                execution = await self._specialist(own, brief, run, worktree)
            if worktree is not None:
                execution.changes, execution.skipped = await asyncio.to_thread(manager.collect_changes, worktree)
                execution.isolated = True
                if execution.skipped:            # a picture, a very large file: the patch does not hold it
                    execution.evidence.append(Evidence("note", "changed but not carried into the patch (binary or too "
                                                       "large): " + ", ".join(execution.skipped[:12])))
                dropped = perimeter.dropped_writes(run.task, [change.path for change in execution.changes])
                if dropped:                      # a role that only reads keeps no change
                    execution.changes = []
                    execution.evidence.append(Evidence("note", dropped))
                if run.assignment.team_role == TESTER and execution.ok:      # outside the gate
                    execution.evidence += await self._tests(own, worktree)
        finally:
            if worktree is not None:
                await manager.remove(worktree)
            if meter is not None:
                agent_runs.install(None)
        execution.seconds = round(time.monotonic() - started, 1)
        execution.tokens = meter.tokens if meter is not None else 0
        if refused:
            execution.evidence.append(Evidence("note", "permissions refused: " + ", ".join(sorted(set(refused)))))
        return execution

    async def _worktree(self, run: TaskRun, own: Any, prior: list):
        """The task's worktree at the project's fixed base (base.py), holding the done changes of the tasks it waits
        for."""
        from engine.agents.specialists.arena_runner import worktree_manager, write_changes

        record = integration.record_of(self.services, run.project, create=True)
        manager = worktree_manager(self.services)
        manager.activate(record.id)
        worktree = await manager.create(Path(run.project.folder), record.id, run.task.seq, context=own,
                                        **base.start(run.project))
        if prior:
            await asyncio.to_thread(write_changes, worktree.path, prior)
            await asyncio.to_thread(manager.rebaseline, worktree, {change.path: change.after for change in prior})
        return manager, worktree

    @staticmethod
    def reviews(run: TaskRun) -> bool:
        """A reviewer task: the team's reviewer fallback, or the reviewer role named directly."""
        return run.assignment.team_role == REVIEWER or run.assignment.agent == REVIEW_ROLE

    def _generator(self, own: Any, run: TaskRun, worktree: Any) -> Callable:
        """generate(name, task, context): one sub-agent run holding the gate, a background slot and the model (the
        time spent getting them is waiting, usage.py), in the task's worktree when it has one."""
        from engine.agents.delegation.background import controller, wait_for_model
        from engine.agents.specialists import specialist_runner
        from engine.agents.specialists.arena_runner import ISOLATED_EXCLUDED_TOOLS, IsolatedServices

        isolation = None
        if worktree is not None:
            isolation = specialist_runner.IsolatedRun(
                project_root=worktree.path, services=IsolatedServices(self.services),  # type: ignore[arg-type]
                label=f"{run.task.id}: {run.task.role}", excluded_tools=ISOLATED_EXCLUDED_TOOLS | {"team_task"},
                kind="project")

        async def generate(name: str, task: str, context: Any) -> Any:
            async with run.gate.generation():
                async with usage.entered(controller(self.services).slots()):
                    with usage.waiting():
                        await wait_for_model(self.services, own.model_name)
                    return await specialist_runner.run_specialist_outcome(name, task, context, isolation)

        return generate

    async def _specialist(self, own: Any, brief: TaskBrief, run: TaskRun, worktree: Any) -> Execution:
        from engine.agents.delegation.outcome import FINISHED, STATUS_TEXT
        from engine.agents.roles import registry
        from engine.agents.specialists.arena_runner import isolated_task

        generate = self._generator(own, run, worktree)
        if registry.get(run.assignment.agent) is not None:      # a PC-7.3 role: its facts, contract and snapshot
            return await self._role(own, brief, run, worktree, generate)
        text = brief.render()
        if worktree is not None:
            text = isolated_task(text, worktree, "")
        outcome = await generate(run.assignment.agent, text, own)
        ok = outcome.status == FINISHED
        return Execution(text=outcome.report or "", ok=ok, run_id=outcome.run_id, steps=outcome.steps,
                         tool_calls=outcome.tool_calls,
                         error="" if ok else STATUS_TEXT.get(outcome.status, outcome.status))

    async def _role(self, own: Any, brief: TaskBrief, run: TaskRun, worktree: Any, generate: Any, name: str = "",
                    check: Callable[[RoleResult], RoleResult] | None = None) -> Execution:
        """run_role (engine/agents/roles/runner.py) in the task's tree; its checked RoleResult (then `check`, code's
        own re-check) goes back as the answer's result block, so the coordinator reads exactly what was kept."""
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
        result = await run_role(name or run.assignment.agent, brief, context, run=role_run)
        if check is not None:
            result = check(result)
        outcome = outcomes[-1] if outcomes else None
        ok = outcome is not None and outcome.status == FINISHED
        text = f"```{RESULT_FENCE}\n{json.dumps(result.to_dict(), ensure_ascii=False)}\n```"
        return Execution(text=text, ok=ok, run_id=getattr(outcome, "run_id", ""), steps=getattr(outcome, "steps", 0),
                         tool_calls=getattr(outcome, "tool_calls", 0),
                         error="" if ok else STATUS_TEXT.get(getattr(outcome, "status", ""), "the role did not run"))

    async def verify_patch(self, project: Project, tasks: list) -> dict:
        """The integration checks of the project's combined patch (checks.py), run by the tester's machinery (the
        team's verify: run_tests in the scratch tree, or the project's configured command)."""
        from engine.agents.delegation.background import detached
        from engine.agents.projects import checks
        from engine.agents.specialists.team_mode import TeamRoles

        settings = self.services.settings
        if not checks.enabled(settings):
            return checks.set_state(project, checks.UNVERIFIED, "the integration checks are off "
                                                           "(agent.project_patch_checks: false)")
        own = detached(self.context, f"{PREFIX}-{project.id[:8]}-checks", [])

        async def tests(worktree: Any, target: str) -> dict | None:
            return await TeamRoles().verify(own, worktree, "", target)

        start = {} if await asyncio.to_thread(checks.on_folder, project) else base.start(project)
        return await checks.verify(self.services, project, tasks, tests, context=own, start=start,
                                   baseline=bool(getattr(settings.agent, "project_patch_baseline", False)))

    async def _tests(self, own: Any, worktree: Any) -> list[Evidence]:
        from engine.agents.specialists.team_mode import TeamRoles

        tests = await TeamRoles().verify(own, worktree, "", "")
        if tests is None:
            return [Evidence("note", "no tests recognised in the project")]
        return [Evidence("test", f"{tests.get('passed', 0)} passed, {tests.get('failed', 0)} failed, "
                                 f"{tests.get('errors', 0)} errors (run by CarlEgid in the task's worktree)")]

    async def _review(self, own: Any, brief: TaskBrief, run: TaskRun, worktree: Any, changes: list) -> Execution:
        """The reviewer role over the earlier tasks' combined diff (given as facts, in a worktree that holds it); its
        verdict is bound to the snapshot it reviewed (run_role) and its findings are re-checked by code."""
        from engine.agents.projects.checks import patch_id
        from engine.agents.projects.review_check import recheck
        from engine.agents.roles import registry
        from engine.coding.strategies.arena import changes_diff

        if not changes or worktree is None:
            return Execution(text=result_block("blocked", "nothing to review: the earlier tasks changed no file",
                                               [], ["no diff to review"]))
        diff = changes_diff(changes)
        given = replace(brief, inputs={**brief.inputs, "diff": diff[:DIFF_FACT_CHARS],
                                       "changed_files": [change.path for change in changes]})
        own_name = run.task.role.replace("_", "-")
        name = own_name if registry.get(own_name) is not None else REVIEW_ROLE
        execution = await self._role(own, given, run, worktree, self._generator(own, run, worktree), name=name,
                                     check=lambda result: recheck(result, worktree.path, diff))
        execution.given = patch_id(changes)          # the version this verdict is about (outcome.py)
        return execution


def executor_for(services: "ToolTurn", project: Project) -> AgentWorkers | None:
    context = context_for(services, project)
    return AgentWorkers(context) if context is not None else None


__all__ = ["AgentWorkers", "TokenMeter", "context_for", "executor_for", "result_block"]
