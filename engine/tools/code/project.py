"""
Code project and restore points.

  open_project   links the chat to a folder of the computer: it becomes the root of
                 paths and searches, and the agent can change its files
                 (it always asks for permission: it is an important grant)
  close_project  unlinks the folder
  undo_changes   undoes the file changes made by edit_file/multi_edit/write_file,
                 going back to before a turn (default: the last one); it can also restore the project as it
                 was before the commands of a turn (git snapshot, or a bounded file copy for projects without
                 git: engine/coding/workspace/command_snapshot.py)
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.coding.workspace.project import project_profile, validate_code_folder
from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, PROJECT_EDITS, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import ConversationStorage, PermissionsSandbox


class OpenProjectTool(Tool):
    name = "open_project"
    group = "code"
    # A folder the user's folder rules deny cannot be opened as the project (validate_code_folder expands like the shell)
    path_scope = PATH_SCOPE_READ
    paths_from_process_cwd = True
    description = (
        "Opens a user's folder as this chat's PROJECT (asks to confirm): relative paths, searches and tests start "
        "there and its files can be changed, with restore points. Returns a short profile."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "Folder"}},
        "required": ["path"],
    }

    def permission_summary(self, arguments: dict) -> str:
        return msg("Open the folder {path} as a project.\n"
                   "CarlEgid will be able to change its files without asking every time (changes can be undone).",
                   path=arguments.get("path"))

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    @staticmethod
    def _own_folder_refusal(arguments: dict, context: ToolContext) -> str | None:
        """CarlEgid's own folders are not the user's project (engine/security/permissions/write_scope.py)."""
        try:
            folder = validate_code_folder(str(arguments.get("path", "")))
        except ValueError:
            return None                                       # run() reports the reason
        from engine.security.permissions.write_scope import open_project_refusal
        return open_project_refusal(folder, context)

    async def prepare(self, arguments: dict, context: ToolContext) -> str | None:
        """Before the confirmation dialog: the user is never asked to open CarlEgid's own folders for the model."""
        return self._own_folder_refusal(arguments, context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            folder = validate_code_folder(str(arguments.get("path", "")))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        if refusal := self._own_folder_refusal(arguments, context):   # callers without the permission step too
            return ToolResult.failure(refusal)
        services: ConversationStorage = context.services
        if context.project_root is not None and Path(context.project_root) != folder:
            from engine.tools.code.background_commands import stop_for_chat
            await stop_for_chat(getattr(context.services, "shells", None), context.conversation_id)     # they ran in the other project
        services.conversations.update_conversation(context.conversation_id, code_folder=str(folder))
        context.project_root = folder                         # already applies to the next steps of this turn
        guard = getattr(context.services, "guard", None)
        if guard is not None:
            guard.for_conversation(context.conversation_id).trust_folder(folder)   # opened (and confirmed) by the user
        from engine.coding.repo_index import start_background_build
        start_background_build(folder)                        # repository index built in the background
        from engine.coding.repo_index import semantic
        semantic.schedule(context.services, folder)           # its embeddings too, once the index exists (residency)
        return ToolResult(f"Project opened: {folder}\n{project_profile(folder)}\n"
                          "Get your bearings with file_outline, find_files and search_code before changing anything.")


class CloseProjectTool(Tool):
    name = "close_project"
    group = "code"
    description = "Closes this chat's code project; nothing on disk changes."
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object", "properties": {}}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ConversationStorage = context.services
        services.conversations.update_conversation(context.conversation_id, code_folder="")
        context.project_root = None
        from engine.tools.code.background_commands import stop_for_chat
        await stop_for_chat(getattr(context.services, "shells", None), context.conversation_id)     # run_shell's background commands end too
        return ToolResult("Project closed.")


class UndoChangesTool(Tool):
    name = "undo_changes"
    project_writes = PROJECT_EDITS        # changes the project's files in place (engine/agents/delegation/writers.py)
    group = "files"
    description = (
        "Undoes this chat's file changes back to BEFORE a turn (later turns too): list the restore points; undo to "
        "checkpoint_id (omitted: latest); undo_commands: the project as before a turn's commands (shows the diff, "
        "asks). Earlier turns ask; deleted files go to the trash."
    )
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "default": "list", "description": "list (default), undo, undo_commands"},
            "checkpoint_id": {"type": "integer", "description": "From list (undo_commands: turn)"},
        },
    }

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "undo_commands":
            return msg("Restore the project as it was before the commands of this turn")
        if arguments.get("checkpoint_id"):
            return msg("Undo the file changes (restore point {checkpoint})", checkpoint=arguments.get("checkpoint_id"))
        return msg("Undo the file changes (latest restore point)")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: PermissionsSandbox = context.services
        store = services.checkpoints
        checkpoints = store.list(context.conversation_id) if store else []
        snapshots = store.snapshots(context.conversation_id) if store and hasattr(store, "snapshots") else []
        if arguments.get("action") == "undo_commands":
            return await self._undo_commands(arguments, context, snapshots)
        if arguments.get("action") != "undo":
            if not checkpoints and not snapshots:
                return ToolResult("No file changes to undo in this chat.")
            lines = []
            if checkpoints:
                lines.append("Restore points (most recent first):")
                lines += [f"- {c['id']}: {c['created_at']} \"{c['label'][:60]}\" -> {len(c['files'])} files"
                          for c in checkpoints]
            if snapshots:
                lines.append("Project snapshots before the commands of a turn (action='undo_commands', checkpoint_id = "
                             "turn):")
                lines += [f"- turn {s.get('turn')}: {s.get('created_at')} ({s.get('ref')}"
                          + (f", copy of {s.get('files')} files" if s.get("kind") == "files" else "") + ")"
                          for s in snapshots]
            return ToolResult("\n".join(lines))
        if not checkpoints:
            return ToolResult.failure("no changes to undo")
        try:
            target = int(arguments.get("checkpoint_id") or checkpoints[0]["id"])
        except (TypeError, ValueError):
            return ToolResult.failure(f"checkpoint_id must be a number from action='list' (got "
                                      f"{arguments.get('checkpoint_id')!r})")
        if target not in {c["id"] for c in checkpoints}:
            return ToolResult.failure(f"restore point {target} not found")
        refusal, remove = await self._confirm_undo(arguments, context, store, target)
        if refusal is not None:
            return refusal
        restored = store.restore(context.conversation_id, target, remove=remove)
        services.file_reads.forget(context.conversation_id, restored)   # the restored files must be read again
        return ToolResult("Changes undone. Files restored:\n" + "\n".join(f"- {p}" for p in restored))

    async def _confirm_undo(self, arguments: dict, context: ToolContext, store, target: int):
        """
        Deletion guard: undoing only the CURRENT turn's own edits needs nothing; undoing earlier turns deletes the
        files they created and rewrites the files they changed, which the user may have kept or edited since: that
        needs the explicit confirmation naming them. Files the undo deletes go to the trash.
        """
        from engine.security.guards.user_files import guard_enabled

        if not guard_enabled(context.services) or not hasattr(store, "restore_targets"):
            return None, None
        from engine.storage.trash import Trash

        trash = Trash.for_services(context.services)

        def remove(path: Path) -> None:
            if trash.keep(path, reason="undo of an earlier turn", conversation_id=context.conversation_id,
                          source=self.name) is None:
                path.unlink(missing_ok=True)

        current = store.turn_number(context.conversation_id)
        touched = store.restore_targets(context.conversation_id, target)
        earlier = [(path, deleted) for number, path, deleted in touched if number != current and path.exists()]
        if not earlier:
            return None, remove
        from engine.security.guards.tool_deletes import confirm_tool_delete

        lines = [("deleted: " if deleted else "rewritten: ") + str(path) for path, deleted in earlier]
        refusal = await confirm_tool_delete(self, arguments, context, [str(path) for path, _ in earlier], lines=lines,
                                            approved_paths=[path for path, deleted in earlier if deleted])
        return refusal, remove

    async def _undo_commands(self, arguments: dict, context: ToolContext, snapshots: list[dict]) -> ToolResult:
        """The project back to the snapshot taken before the commands of a turn, after an explicit confirmation."""
        from engine.coding.workspace import command_snapshot

        if not snapshots:
            return ToolResult.failure("no snapshot before commands in this chat (taken before the first command of a turn "
                                      "in an open project; projects without git only within the size caps)")
        wanted = arguments.get("checkpoint_id")
        snapshot = next((s for s in snapshots if wanted is None or str(s.get("turn")) == str(wanted)), None)
        if snapshot is None:
            return ToolResult.failure(f"no snapshot for turn {wanted}")
        try:
            rows = await asyncio.to_thread(command_snapshot.differences, snapshot)
        except Exception as exc:
            return ToolResult.failure(f"snapshot not readable: {exc}")
        if not rows:
            return ToolResult("Nothing to restore: the project is as it was before the commands of that turn.")
        services: PermissionsSandbox = context.services
        permissions = services.permissions
        if not hasattr(permissions, "confirm_destructive"):
            return ToolResult.failure("restoring the snapshot needs an explicit confirmation, not available here")
        outcome = await permissions.confirm_destructive(
            context.conversation_id, self.name, arguments, self.permission_summary(arguments),
            command_snapshot.preview(snapshot, rows), context.emit)
        if outcome != "confirmed":
            return ToolResult.failure("the user DENIED the permission for this action. Do not retry it: propose an "
                                      "alternative.")
        restored = await asyncio.to_thread(command_snapshot.restore, snapshot, rows)
        services.file_reads.forget(context.conversation_id, restored)
        return ToolResult(f"Project restored as before the commands of turn {snapshot.get('turn')}. Files:\n"
                          + "\n".join(f"- {status} {path}" for status, path in rows[:60]))
