"""The CameraNotifyTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.domains.everyday.cameras import tool_schemas as s
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, IMAGE_EXTENSIONS, _archive,
)



class CameraNotifyTool(DomainTool):
    name = "camera_notify"
    group = GROUP
    description = ("Notifies the owner with one sentence: without channel in CarlEgid's notifications and as Web Push "
                   "to the subscribed devices; with channel (a paired messaging channel, e.g. telegram) the sentence "
                   "is sent there, with the photo of the archive item given by item_id when the channel can send "
                   "files. A channel message leaves this computer and needs the user's confirmation.")
    input_schema = s.NOTIFY_SCHEMA
    annotations = s.NOTIFY_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return bool(arguments.get("channel"))

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        # With a channel the photo / sentence leaves this computer; without one only the Web Push does, and a
        # confidential chat's push carries no content (engine/integrations/push_notifications.py, push_notice)
        return str(arguments.get("channel") or "").strip()

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        text = " ".join(str(arguments.get("text") or "").split())[:300]
        if not text:
            return ToolResult.failure("give the sentence of the notification")
        channel = str(arguments.get("channel") or "").strip().lower()
        if not channel:
            tasks = getattr(getattr(context.services, "scheduler", None), "tasks", None)
            if tasks is None:
                return ToolResult.failure("notifications are not available")
            tasks.notify(context.user_id, "CarlEgid — cameras", text, context.conversation_id)
            return ToolResult("Notification sent (CarlEgid + push to the subscribed devices).")
        manager = getattr(context.services, "channels", None)
        adapter = manager.get(channel) if manager is not None else None
        if adapter is None:
            return ToolResult.failure(f"no {channel} channel is set up")
        state = adapter.load_state()
        if not state.paired:
            return ToolResult.failure(f"the {channel} channel is not paired with your account")
        address = adapter.address(state)
        item = _archive(context).get(str(arguments.get("item_id") or "")) if arguments.get("item_id") else None
        photo = next((Path(f) for f in (item.files if item else []) if Path(f).suffix.lower() in IMAGE_EXTENSIONS
                      and Path(f).exists()), None)
        if photo is not None and adapter.supports_files:
            from engine.integrations.channels.cards import OutgoingFile
            await adapter.send_file(address, OutgoingFile(photo, photo.name, "image/jpeg" if photo.suffix.lower() != ".png"
                                                          else "image/png", photo.stat().st_size), caption=text)
            return ToolResult(f"Sent to {channel} with the photo.")
        await adapter.send(address, text)
        return ToolResult(f"Sent to {channel}" + (" (no photo: none in that item)." if item else "."))
