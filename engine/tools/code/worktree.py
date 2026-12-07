"""
The chat's isolated worktree for the model (as Claude Code's EnterWorktree / ExitWorktree), over the same functions as
the user's "/worktree" (engine/coding/workspace/chat_worktree.py), so the dialog of /worktree shows what the model did.

  enter_worktree   the chat works in an isolated copy of its code folder (a git worktree on a new branch) from the
                   next step on: paths, edits, tests and commands go there, the user's folder is untouched. Asks
                   (policy "ask"); refused in plan mode, for a network user and in a delegated run
  exit_worktree    keep     back to the real folder, the copy KEPT as it is (no dialog: nothing changes on disk)
                   merge    the copy's changes written into the real folder (restore point), then the copy closed;
                            asks EVERY time (full access and "always allow" do not apply)
                   discard  the copy to CarlEgid's trash: the explicit destructive confirmation, always

  with_exit_tool()  a turn that works in the chat's worktree is offered exit_worktree (no worktree: tools unchanged)
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, PermissionsSandbox, ToolCatalogue, ToolTurn
from engine.tools.framework.base import PermissionPlan, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)

KEEP, MERGE, DISCARD = "keep", "merge", "discard"
ACTIONS = (KEEP, MERGE, DISCARD)
MAX_SHOWN_FILES = 12


# --------------------------------------------------------------------------- #
# Shared checks
# --------------------------------------------------------------------------- #

def _refusal(context: ToolContext) -> str:
    """Why the chat's worktree cannot change from this call ("" = it can)."""
    if context.plan_mode:
        return "not in plan mode or a read-only turn: the worktree changes the folder the chat works in"
    if context.restricted:
        return "only the owner of this computer can run a chat in a worktree"
    if int(getattr(context, "delegation_depth", 0) or 0) > 0:
        return "a delegated agent cannot move the chat into or out of a worktree: the main agent does it"
    return ""


def _conversation(services: ConversationStorage, conversation_id: str) -> dict | None:
    return services.conversations.get_conversation(conversation_id)


def _listed(paths: list[str]) -> str:
    shown = ", ".join(paths[:MAX_SHOWN_FILES])
    return shown + (f" (+{len(paths) - MAX_SHOWN_FILES})" if len(paths) > MAX_SHOWN_FILES else "")


# --------------------------------------------------------------------------- #
# enter_worktree
# --------------------------------------------------------------------------- #

class EnterWorktreeTool(Tool):
    name = "enter_worktree"
    group = "code"
    owner_only = True
    keyword_only = True
    description = (
        "Moves this chat into an isolated copy of its open code folder (a git worktree on a new branch; asks): from "
        "the next step every path, edit, test and command works in the copy, the user's folder stays untouched. "
        "End with exit_worktree."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object", "properties": {}}

    def permission_summary(self, arguments: dict) -> str:
        return msg("Run this chat in an isolated worktree: a copy of the project on a new branch. Your folder is not "
                   "touched until you merge.")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace import chat_worktree

        if refusal := _refusal(context):
            return ToolResult.failure(refusal)
        services: ToolTurn = context.services
        conversation = _conversation(services, context.conversation_id)
        if conversation is None:
            return ToolResult.failure("this chat was not found")
        try:
            worktree = await chat_worktree.start(services, conversation)
        except chat_worktree.ChatWorktreeError as exc:
            return ToolResult.failure(f"{exc}. Open the code folder with open_project first.")
        context.project_root = worktree.path                  # already applies to the next steps of this turn
        try:                                                  # the copy's setup (it may ask its own permission)
            from engine.coding.workspace.copy_setup import run_pending_chat_setup
            await run_pending_chat_setup(services, context)
        except Exception as exc:                              # the setup is a help: the copy is usable without it
            logger.warning("Setup of the worktree %s not run: %s", worktree.path, exc)
        await context.status(msg("The chat now works in an isolated worktree"))
        branch = f" on the branch {worktree.branch}" if worktree.branch else ""
        return ToolResult(
            f"Isolated worktree: {worktree.path}{branch} (a copy of {worktree.source}). From now on relative paths, "
            f"edits, tests and commands work there; {worktree.source} is not touched. When the work is done call "
            "exit_worktree: keep (the copy stays for the user), merge (its changes into the real folder) or discard.",
            enable_tools=["exit_worktree"])


# --------------------------------------------------------------------------- #
# exit_worktree
# --------------------------------------------------------------------------- #

class ExitWorktreeTool(Tool):
    name = "exit_worktree"
    group = "code"
    owner_only = True
    keyword_only = True
    description = (
        "Leaves this chat's isolated worktree: keep (back to the real folder, the copy kept for the user), merge (its "
        "changed files written into the real folder, asks) or discard (the copy to the trash, asks)."
    )
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {"action": {"type": "string", "enum": list(ACTIONS), "default": KEEP,
                                  "description": "keep (default), merge or discard"}},
    }

    @staticmethod
    def _action(arguments: dict) -> str:
        return str(arguments.get("action") or KEEP).strip().lower()

    def permission_summary(self, arguments: dict) -> str:
        if self._action(arguments) == DISCARD:
            return msg("Discard the isolated worktree: the copy goes to the trash (restorable); your project folder "
                       "is not touched.")
        if self._action(arguments) == MERGE:
            return msg("Merge the isolated worktree: its changed files are written into your project folder (with a "
                       "restore point), then the copy is closed.")
        return msg("Leave the isolated worktree and keep it")

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return self._action(arguments) == MERGE

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return self._action(arguments) == MERGE              # writes the user's folder: never pre-approved

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        action = self._action(arguments)
        if action == KEEP:
            return PermissionPlan(skip=True)                 # nothing changes on disk
        if action == DISCARD:
            return PermissionPlan(confirms_itself=True)      # one dialog: the destructive confirmation in run()
        changed = self._changed(context)
        if changed is None:
            return None
        return PermissionPlan(summary=msg("Merge the isolated worktree into {folder}: {count} changed files ({files})",
                                          folder=changed[0], count=len(changed[1]), files=_listed(changed[1])))

    @staticmethod
    def _changed(context: ToolContext) -> tuple[str, list[str]] | None:
        """(real folder, changed files) of the chat's worktree; None when there is none or it cannot be read."""
        from engine.coding.workspace import chat_worktree

        try:
            worktree = chat_worktree.current(context.services, context.conversation_id)
            if worktree is None:
                return None
            changes, _ = chat_worktree.changes_of(context.services, worktree)
        except Exception as exc:                             # the dialog falls back to the plain summary
            logger.debug("Worktree changes not listed: %s", exc)
            return None
        return str(worktree.source), [f"{c.status}: {c.path}" for c in changes]

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace import chat_worktree

        action = self._action(arguments)
        if action not in ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: keep, merge or discard")
        if refusal := _refusal(context):
            return ToolResult.failure(refusal)
        services: PermissionsSandbox = context.services
        worktree = chat_worktree.current(services, context.conversation_id)
        if worktree is None or (worktree.left and action == KEEP):
            return ToolResult.failure("this chat is not working in a worktree")
        main = worktree.source
        try:
            if action == KEEP:
                await asyncio.to_thread(chat_worktree.leave, services, worktree)
                text = (f"Left the worktree: {worktree.path} is kept as it is"
                        + (f" (branch {worktree.branch})" if worktree.branch else "")
                        + f". This chat works in {main} again; the user can merge or discard the copy with /worktree, "
                          "enter_worktree goes back into it.")
            elif action == MERGE:
                merged = await asyncio.to_thread(chat_worktree.merge, services, context.conversation_id, worktree)
                try:
                    closed = await chat_worktree.discard(services, context.conversation_id, worktree)
                except chat_worktree.ChatWorktreeError as exc:     # merged all the same: the copy stays, left
                    await asyncio.to_thread(chat_worktree.leave, services, worktree)
                    closed = {"kept": str(exc)}
                text = self._merged_text(merged, closed, main)
            else:
                changes, _ = await asyncio.to_thread(chat_worktree.changes_of, services, worktree)
                from engine.security.guards.tool_deletes import confirm_tool_delete
                lines = [str(worktree.path), *(f"{c.status}: {c.path}" for c in changes)]
                refused = await confirm_tool_delete(self, arguments, context, [str(worktree.path)], lines=lines)
                if refused is not None:
                    return refused
                closed = await chat_worktree.discard(services, context.conversation_id, worktree)
                text = (f"Worktree discarded: the copy with {len(changes)} changed files is in CarlEgid's trash; "
                        f"{main} was not touched." + self._branch_note(closed))
        except chat_worktree.ChatWorktreeError as exc:
            return ToolResult.failure(str(exc))
        if Path(main).is_dir():
            context.project_root = Path(main)                 # the next steps work in the real folder again
        await context.status(msg("The chat works in its project folder again"))
        return ToolResult(text)

    @classmethod
    def _merged_text(cls, merged: dict, closed: dict, main: Path) -> str:
        written = list(merged.get("written") or [])
        text = (f"Merged {len(written)} files into {main}" + (f": {_listed(written)}" if written else "")
                + (f" (restore point {merged['checkpoint_id']}, undo_changes reverts it)" if merged.get("checkpoint_id")
                   else "") + (f". The copy could not be closed ({closed['kept']}): it is kept, left"
                               if closed.get("kept") else ". The worktree is closed")
                + "; this chat works in the real folder again.")
        if merged.get("skipped"):
            text += f" Not carried over (binary or too large): {_listed(list(merged['skipped']))}."
        return text + cls._branch_note(closed)

    @staticmethod
    def _branch_note(closed: dict) -> str:
        kept = closed.get("branch_kept")
        return f" The branch {kept} was kept: it has commits that are not merged." if kept else ""


# --------------------------------------------------------------------------- #
# Turn tools
# --------------------------------------------------------------------------- #

def with_exit_tool(services: ToolCatalogue, tools: list, in_worktree: bool) -> list:
    """The turn's tools plus exit_worktree when the turn works in the chat's worktree (else unchanged)."""
    if not in_worktree or any(tool.name == ExitWorktreeTool.name for tool in tools):
        return tools
    tool = services.tools.get(ExitWorktreeTool.name)
    return tools + [tool] if tool is not None else tools
