"""
run_role: one role on one task of a project (the project coordinator's entry point; usable by any caller).

    result = await run_role("tester", brief, context)        # brief: handoff.TaskBrief, context: a ToolContext

  1. facts      what code establishes first: for the patch integrator, the workers' patches of brief.inputs
                ({"patches": [{"name", "files", "diff"}], "checks": ["pytest -q"], "keep_on_failure": false})
                integrated in the brief's tree (context.project_root, the project's integration worktree) by
                engine/coding/workspace/patch_integration.integrate, the checks through the sandbox
                (run_worktree_tests); for a reviewer given a diff (brief.inputs {"diff", "changed_files"}: a
                project's reviewer task, the earlier tasks' combined changes already in its tree), that diff; for the
                tester and the reviewer, the snapshot before they start;
  2. the role   brief.render() + the facts as its first message, run as a delegated sub-agent with the role's own
                definition (custom_specialist: its tools, read-only mode, no nested delegation): the same machinery as
                delegate_task(agent=<role>), never the user's agent file of the same name;
  3. the check  RoleResult.from_text of its answer, then contract.finish: the artefact, the snapshot the verdict is
                bound to (the tree as it is when the role ends), the integrator's status capped by the code's report.

`run` and `snapshot` are injectable (tests use fakes: no model, no git).
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path
from typing import Awaitable, Callable

from engine.agents.projects.handoff import RoleResult, TaskBrief
from engine.agents.roles import contract, registry
from engine.coding.workspace import patch_integration as integration
from engine.coding.workspace.work_snapshot import snapshot_of
from engine.tools.framework.base import ToolContext

RoleRun = Callable[[str, str, ToolContext], Awaitable[str]]
FACTS_TITLE = "Facts established by code (do not redo them):"
REVIEW_ARTEFACTS = ("review_verdict", "release_verdict", "performance")      # roles that review a given change


async def default_run(name: str, task: str, context: ToolContext) -> str:
    """The role as a delegated sub-agent (engine/agents/specialists/specialist_runner.py); its report text."""
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    outcome = await run_specialist_outcome(name, task, context)
    return outcome.report or ""


def checks_for(context: ToolContext, commands: list[str], loop: asyncio.AbstractEventLoop) -> integration.Checks:
    """The integration's checks: each command through the sandbox (run_worktree_tests), from the worker thread."""
    from engine.agents.specialists.arena_runner import run_worktree_tests

    def run(root: Path) -> list[integration.CheckRun]:
        found = []
        for command in commands or [""]:            # "" = the project's own tests, recognised by the runner
            future = asyncio.run_coroutine_threadsafe(run_worktree_tests(context, root, command, ""), loop)
            tests = future.result()
            ok = tests is not None and not (tests.get("failed") or tests.get("errors")) and bool(tests.get("passed"))
            output = "" if tests is None else str(tests.get("output") or "")
            found.append(integration.CheckRun(command or "project tests", ok, output or (
                "no tests recognised" if tests is None else "")))
        return found

    return run


async def run_role(name: str, brief: TaskBrief, context: ToolContext, run: RoleRun | None = None,
                   snapshot: Callable[[Path], str] = snapshot_of) -> RoleResult:
    """The checked RoleResult of the role on the brief (module docstring); KeyError for an unknown role."""
    role = registry.get(name)
    if role is None:
        raise KeyError(f"no role named {name!r} (roles: {', '.join(registry.names())})")
    root = Path(context.project_root) if context.project_root is not None else None
    facts: list[str] = []
    report = None
    if role.name == "patch-integrator":
        if root is None:
            report = integration.IntegrationReport(integration.ASK_USER, questions=[
                "No project folder: in which worktree should the patches be combined?"])
        else:
            inputs = brief.inputs or {}
            commands = [str(c) for c in inputs.get("checks") or [] if str(c).strip()]
            wanted = inputs.get("run_checks", True)
            checks = checks_for(context, commands, asyncio.get_running_loop()) if wanted else None
            report = await asyncio.to_thread(integration.integrate, root, integration.worker_patches(
                inputs.get("patches")), checks, bool(inputs.get("keep_on_failure")))
        facts.append(report.text())
    diff = str((brief.inputs or {}).get("diff") or "")
    if diff.strip() and role.artefact in REVIEW_ARTEFACTS:
        changed = ", ".join(str(path) for path in (brief.inputs or {}).get("changed_files") or [])
        facts.append(f"Changes to review ({changed or 'see the diff'}; already in your working tree):\n"
                     f"```diff\n{diff}\n```")
    if role.binds_snapshot and root is not None:
        facts.append(f"Snapshot now: {await asyncio.to_thread(snapshot, root) or 'none (not a git project)'}")
    task = brief.render() + (f"\n\n{FACTS_TITLE}\n" + "\n".join(facts) if facts else "")
    sub = copy.copy(context)
    sub.custom_agent_definition = role.definition   # this role, never a user's agent of the same name
    text = await (run or default_run)(role.name, task, sub)
    result = RoleResult.from_text(text)
    now = await asyncio.to_thread(snapshot, root) if role.binds_snapshot and root is not None else None
    return contract.finish(role, result, snapshot_now=now, integration=report)
