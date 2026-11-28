"""
send_to_phone: a message from CarlEgid to the OWNER on his phone, through a paired channel (Telegram first; Discord,
Matrix, Signal, email when paired). The owner's request (2026-10-23): asked "scrivimi su telegram la posizione del
pub", she answered she could not send messages anywhere.

The recipient is fixed: the paired account of the owner (engine/integrations/channels: one pairing, owner only), so
the tool can never write to anybody else; network users and other accounts never get it. Files are those of this
chat's outputs (or any readable file of the owner's), sent as photos / documents where the channel supports them.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.tools.framework.base import PermissionPlan, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

MAX_FILES = 5
def prefix() -> str:
    """Every message she sends starts with her name (the owner's rule, 2026-10-23; her name since 2026-11-05); from a
    turn in CarlEgid.SYSTEM's chat, CarlEgid's (CHS-2: prompts.identity follows the chat's side)."""
    from engine.agents.prompts.identity import assistant_name
    return f"{assistant_name()}: "


class SendToPhoneTool(Tool):
    name = "send_to_phone"
    description = (
        "Send a message to the OWNER on his phone through his paired messaging app (Telegram, or the paired "
        "Discord / Matrix / Signal / email): text, a link (a Google Maps link for a place or a route), files you "
        "made. Only to him, never to anybody else.")
    group = "channels"
    path_scope = "file_read"
    path_arguments = ("files",)
    input_schema = {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "Text of the message"},
            "files": {"type": "array", "items": {"type": "string"}, "description": "Files to attach (paths)"},
            "channel": {"type": "string", "enum": ["telegram", "discord", "matrix", "signal", "email"],
                        "default": "telegram", "description": "The paired app to use"},
        },
        "required": ["message"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        return PermissionPlan(skip=True)                 # its only recipient is the owner himself

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.security.auth.access_policy import user_is_owner

        users = getattr(context.services, "users", None)
        user = users.get(context.user_id) if users is not None and context.user_id else None
        if getattr(context, "restricted", False) or not user_is_owner(user):
            return ToolResult.failure("only the owner can receive messages on his phone")
        channels = getattr(context.services, "channels", None)
        if channels is None:
            return ToolResult.failure("the messaging channels are off (feature channels)")
        text = str(arguments.get("message") or "").strip()
        if not text:
            return ToolResult.failure("empty message")
        text = text if text.startswith(prefix()) else prefix() + text
        files = []
        for raw in (arguments.get("files") or [])[:MAX_FILES]:
            path = Path(os.path.expanduser(str(raw)))
            path = path if path.is_absolute() else context.workspace / path
            if not path.is_file():
                return ToolResult.failure(f"file not found: {raw}")
            files.append(path.resolve())
        try:
            label = await channels.send_to_owner(text, files, str(arguments.get("channel") or "").strip().lower())
        except Exception as exc:
            return ToolResult.failure(f"not sent: {exc}")
        return ToolResult(f"Sent to the owner on {label}" + (f" with {len(files)} file(s)." if files else "."))
