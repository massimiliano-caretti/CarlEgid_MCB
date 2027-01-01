"""
Merging the chat's isolated runs into its open project (SG-7): the coordinator of engine/coding/run_merge with the
hooks of a chat. `arena` action "merge" (a turn) and POST /api/arena/{id}/merge (the card's button) both call
merge_in_chat() after the permission dialog.

  model        the chat's model, one call per conflicting code file (nothing when no file conflicts)
  tests        the tests covering the touched files (verification/impact.select_tests: named after them, importing
               them, their conftest; a configuration file = the whole suite), run in the sandbox as the arena runs
               them (run_worktree_tests); none related = said so, never a pass
  rebuild      a generated file's command declared in CarlEgid.md (merge: regenerate:), asked like the project hooks
               and run in the sandbox with the project as its writable folder
  restore      ONE restore point for the whole merge: undo_changes takes every merged run back at once
Each merged run's record turns "applied" (its card says so); a run left for the user stays "ready" with its card.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.run_merge import coordinator
from engine.coding.run_merge.report import MergeReport
from engine.coding.run_merge.runs import ready_records, run_of
from engine.core.i18n import msg

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess, PermissionsSandbox, ToolTurn
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

MAX_TEST_FILES = 8                   # more related test files than this: the project's whole suite runs once
REBUILD_TIMEOUT_S = 600
MERGED_MESSAGE = "merged"


class NothingToMerge(ValueError):
    """Fewer than two runs are ready to merge (str(exc) says why, for the model)."""


def merge_candidates(services: "PermissionsSandbox", conversation_id: str, project_root: str) -> list:
    from engine.coding.strategies.arena import arena_store

    return ready_records(arena_store(services), conversation_id, project_root)


def chosen_records(services: "PermissionsSandbox", conversation_id: str, project_root: str,
                   chosen: list[str] | None) -> list:
    """The records to merge: the chosen ids among the ready ones (in that order), else every ready one."""
    ready = merge_candidates(services, conversation_id, project_root)
    if chosen:
        by_id = {record.id: record for record in ready}
        missing = [run_id for run_id in chosen if run_id not in by_id]
        if missing:
            raise NothingToMerge(f"not ready to merge in this chat's project: {', '.join(missing)} (only isolated "
                                 f"runs waiting for a decision can be merged)")
        ready = [by_id[run_id] for run_id in dict.fromkeys(chosen)]
    if len(ready) < 2:
        raise NothingToMerge("fewer than two isolated runs of this chat are ready for this project: apply the "
                             "single run from its card instead")
    return ready


# --------------------------------------------------------------------------- #
# The hooks of a chat
# --------------------------------------------------------------------------- #

def _ask(context: "ToolContext"):
    services: "ModelAccess" = context.services
    model = context.model_name or services.settings.ollama.default_model

    async def ask(prompt: str) -> str:
        reply = await services.ollama.chat(model, [{"role": "user", "content": prompt}], think=False,
                                           options={"temperature": 0.1, "seed": 7})
        return reply.get("content", "") if isinstance(reply, dict) else str(reply)
    return ask


def _tests(context: "ToolContext"):
    from engine.agents.specialists.arena_runner import run_worktree_tests
    from engine.coding.verification.impact import select_tests

    async def tests(root: Path, paths: list[str]) -> coordinator.RelatedTests:
        selection = await asyncio.to_thread(select_tests, root, paths)
        if selection.empty:
            return coordinator.RelatedTests(coordinator.NONE, msg("no test covers the touched files"))
        targets = [""] if selection.full or len(selection.files) > MAX_TEST_FILES else selection.files
        passed = failed = errors = 0
        failing: list[str] = []
        for target in targets:
            result = await run_worktree_tests(context, root, "", target)
            if result is None:
                continue
            passed, failed, errors = passed + result["passed"], failed + result["failed"], errors + result["errors"]
            failing += [str(name) for name in result.get("failing_names") or []]
        if not (passed or failed or errors):
            return coordinator.RelatedTests(coordinator.NONE, msg("no related test could run"))
        detail = (msg("{passed} passed, {failed} failed, {errors} errors (the whole suite)", passed=passed,
                      failed=failed, errors=errors) if targets == [""] else
                  msg("{passed} passed, {failed} failed, {errors} errors ({files})", passed=passed, failed=failed,
                      errors=errors, files=", ".join(targets)))
        status = coordinator.FAILED if failed or errors else coordinator.PASSED
        return coordinator.RelatedTests(status, detail, failing)
    return tests


def _rebuild(context: "ToolContext"):
    async def rebuild(root: Path, path: str, command: str) -> str:
        from engine.coding.workspace.project_hooks import HOOKS_FILE, Hook, HookSet, authorize
        from engine.core.platform.os_support import sandboxed_shell_argv
        from engine.sandbox.core import PURPOSE_INSTALL, plan_for
        from engine.tools.code.execution import run_process

        services: "ToolTurn" = context.services
        hook_set = HookSet(root, [Hook("merge", command, REBUILD_TIMEOUT_S, "", HOOKS_FILE)])
        refusal = await authorize(services, context, hook_set, summary=msg(
            "Rebuild {path} after the merge with the project's command:\n\n{command}", path=path, command=command))
        if refusal:
            return refusal
        plan = plan_for(context, purpose=PURPOSE_INSTALL, writable=[root], cwd=root, include_project=False,
                        timeout_s=REBUILD_TIMEOUT_S)
        code, output = await run_process(sandboxed_shell_argv(plan.prefix, command), root, REBUILD_TIMEOUT_S,
                                         base_env=plan.environment())
        return "" if code == 0 else f"exit code {code}: {output.strip()[-300:]}"
    return rebuild


# --------------------------------------------------------------------------- #
# The merge of a chat
# --------------------------------------------------------------------------- #

async def merge_in_chat(context: "ToolContext", chosen: list[str] | None = None) -> MergeReport:
    """Merges the chat's ready isolated runs (or the chosen ones, in that order) into its open project."""
    from engine.coding.strategies.arena import STATUS_APPLIED, arena_store

    if context.project_root is None:
        raise NothingToMerge("no project open: the runs are merged into the chat's open project")
    root = Path(context.project_root).resolve()
    services: "PermissionsSandbox" = context.services
    records = await asyncio.to_thread(chosen_records, services, context.conversation_id, str(root), chosen)
    checkpoints = services.checkpoints
    checkpoint_id = None
    if checkpoints is not None:
        checkpoint_id = checkpoints.begin(context.conversation_id, f"Merge of {len(records)} isolated runs")

    def before_write(target: Path, original: bytes | None) -> None:
        if checkpoints is not None:
            checkpoints.save_original(context.conversation_id, target, original)

    hooks = coordinator.MergeHooks(ask=_ask(context), tests=_tests(context), rebuild=_rebuild(context),
                                   before_write=before_write, status=context.status)
    report = await coordinator.merge_runs(root, [run_of(record) for record in records], hooks,
                                          [record.id for record in records] if chosen else None)
    report.checkpoint_id = checkpoint_id
    store = arena_store(services)
    by_id = {record.id: record for record in records}
    for outcome in report.merged:
        record = by_id[outcome.run_id]
        record.status, record.applied_attempt = STATUS_APPLIED, run_of(record).attempt
        record.checkpoint_id, record.message = checkpoint_id, MERGED_MESSAGE
        await asyncio.to_thread(store.save, record)
    if report.merged:
        services.file_reads.forget_conversation(context.conversation_id)   # the merged files must be read again
    return report


def merge_hint(services: "PermissionsSandbox", conversation_id: str, project_root: Path | None) -> str:
    """A line for the model when two or more isolated runs of the chat wait ("" otherwise)."""
    if project_root is None:
        return ""
    ready = merge_candidates(services, conversation_id, str(Path(project_root).resolve()))
    if len(ready) < 2:
        return ""
    return (f"\n{len(ready)} isolated runs of this chat are ready for this project: if the user wants them all, "
            f"arena(action='merge') merges them one at a time (conflicts resolved keeping both, tests after each).")
