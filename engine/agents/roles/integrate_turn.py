"""
The patch integrator's real integration in its own chat turn ("@patch-integrator ..."): `arena` with action
"integrate", a call the permission flow asks like any edit of the project (the tool asks for it every time).

The workers' patches are the ```patches``` block of the user's latest message (turn_facts.patches_of: a diff, a
branch or a patch file per worker), the same ones the turn's facts checked in a temporary index. Code then does it all
in the open project (engine/coding/workspace/patch_integration.integrate): ownership, the patches applied in order by
git, the checks through the sandbox (run_worktree_tests: the test_command given, else the project's tests), and the
rollback of everything applied when a patch conflicts or a check fails. A restore point is made first, so the
combined change can be undone like any edit (undo_changes, the chat's restore points). The model only explains the
report and asks the questions it lists.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.workspace import patch_integration as integration

if TYPE_CHECKING:
    from engine.core.service_views import ChatWorkspace
    from engine.tools.framework.base import ToolContext

JSON_CHARS = 4000


class IntegrationRefused(ValueError):
    """Nothing to integrate here (str(exc) says why, for the model and the user)."""


def last_user_text(services: "ChatWorkspace", conversation_id: str) -> str:
    conversation = services.conversations.get_conversation(conversation_id) or {}
    for message in reversed(conversation.get("messages") or []):
        if message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _restore_point(services: "ChatWorkspace", conversation_id: str, root: Path,
                   patches: list[integration.WorkerPatch]) -> int | None:
    """The files the patches touch, saved as they are now (the restore point undo_changes goes back to)."""
    checkpoints = services.checkpoints
    if checkpoints is None:
        return None
    names = ", ".join(patch.name for patch in patches)
    checkpoint_id = checkpoints.begin(conversation_id, f"Patch integration: {names}"[:200])
    for path in dict.fromkeys(path for patch in patches for path in integration.patch_paths(patch.diff)):
        target = (root / path).resolve()
        if target.is_relative_to(root.resolve()):
            checkpoints.save_original(conversation_id, target, target.read_bytes() if target.is_file() else None)
    return checkpoint_id


async def integrate_in_turn(context: "ToolContext", test_command: str = "") -> integration.IntegrationReport:
    """The real integration of the turn's patches in the open project; IntegrationRefused when there is nothing to
    integrate (no project, no ```patches``` block, a worker's patch that could not be read)."""
    from engine.agents.roles.runner import checks_for
    from engine.agents.roles.turn_facts import patches_of

    if context.project_root is None:
        raise IntegrationRefused("no project open: the patches are combined in the open project")
    root = Path(context.project_root)
    services: "ChatWorkspace" = context.services
    text = await asyncio.to_thread(last_user_text, services, context.conversation_id)
    patches, problems = await asyncio.to_thread(patches_of, text, root)
    if problems:
        raise IntegrationRefused("the patches could not be read: " + "; ".join(problems))
    if not patches:
        raise IntegrationRefused("no ```patches``` block in the user's last message: nothing to integrate")
    if integration.assess(patches).ok:
        await asyncio.to_thread(_restore_point, services, context.conversation_id, root, patches)
    checks = checks_for(context, [test_command] if test_command.strip() else [], asyncio.get_running_loop())
    report = await asyncio.to_thread(integration.integrate, root, patches, checks, False)
    if report.applied and not report.rolled_back:
        services.file_reads.forget_conversation(context.conversation_id)   # the changed files must be read again
    return report


def report_text(report: integration.IntegrationReport) -> str:
    lines = [report.text()]
    if report.ok:
        lines.append("Integrated in the project's working tree with a restore point (undo_changes takes it back); "
                     "nothing was committed.")
    lines.append("Integration report (JSON): " + json.dumps(report.to_dict(), ensure_ascii=False)[:JSON_CHARS])
    return "\n".join(lines)
