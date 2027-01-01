"""The CameraArchiveCleanupTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import tool_schemas as s
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _archive, _item_line, settings_of,
)



class CameraArchiveCleanupTool(DomainTool):
    name = "camera_archive_cleanup"
    group = GROUP
    description = ("Retention of CarlEgid's camera archive: without apply it only lists the items older than the "
                   "cameras.retention_days setting (0 = keep everything); with apply=true, after the user's "
                   "confirmation, it moves their files (only files inside the archive folder) to CarlEgid's trash, "
                   "restorable from the Trash view, and marks the items as trashed. Deletes nothing directly.")
    input_schema = s.CLEANUP_SCHEMA
    annotations = s.CLEANUP_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return bool(arguments.get("apply"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        days = int(settings_of(context.services).retention_days)
        archive = _archive(context)
        old = archive.expired(days)
        if days <= 0:
            return ToolResult("Retention is off (cameras.retention_days: 0): everything is kept.")
        if not old:
            return ToolResult(f"No archived item is older than {days} days.")
        copies = archive.chat_copies(old)
        kept = (f"\n{copies} copies of these files shown in chats stay where they are (delete those chats or files "
                "to remove them)." if copies else "")
        if not arguments.get("apply"):
            return ToolResult(f"{len(old)} items older than {days} days could go to CarlEgid's trash:\n"
                              + "\n".join(_item_line(i) for i in old[:50]) + kept
                              + "\nAsk the user, then call with apply=true.")
        from engine.storage.trash import Trash
        moved, problems = archive.to_trash(old, Trash.for_services(context.services), context.conversation_id)
        text = f"{moved} files moved to CarlEgid's trash (restorable from the Trash view)." + kept
        return ToolResult(text + ("\n" + "\n".join(problems) if problems else ""))
