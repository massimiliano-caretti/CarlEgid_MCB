"""The HABackupTool tool."""

from __future__ import annotations

import json
import time

from engine.domains.everyday.homeassistant.client import HAError
from engine.tools.framework.base import ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, audit, confirm


class HABackupTool(HATool):
    name = "ha_backup"
    read_only = False
    owner_tool = True
    description = ("Home Assistant backups on the server: create one now (with the server's automatic backup "
                   "settings when it has them); restore one ONLY when the user explicitly asked for that restore, "
                   "naming the backup: the user confirms it in a dialog every time, then Home Assistant restarts and "
                   "its current configuration is replaced. Every call needs the permission. To list the backups: "
                   "ha_system part=backups.")
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["create", "restore"], "description": "What to do"},
        "name": {"type": "string", "description": "create: the backup's name, used only by Home Assistant versions "
                                                  "without automatic backup settings; omitted: 'CarlEgid <date time>'"},
        "backup_id": {"type": "string", "description": "restore: the backup's id (ha_system part=backups)"},
        "user_asked_restore": {"type": "boolean", "description": "true only if the user explicitly asked to restore"}},
        "required": ["action"]}

    def requires_confirmation(self, arguments, context):
        return True                                     # even with an "auto" policy

    async def act(self, client, session, arguments, context):
        action = str(arguments.get("action"))
        if action == "create":
            name = str(arguments.get("name") or f"CarlEgid {time.strftime('%Y-%m-%d %H:%M')}")
            async with client.ws() as ws:
                try:
                    result = await ws.call("backup/generate_with_automatic_settings")
                except HAError as exc:
                    if exc.code != "unknown_command":
                        raise
                    result = await ws.call("backup/generate", name=name)
            audit(context, self.name, {"action": "create", "name": name}, "ok", json.dumps(result)[:400])
            return ToolResult(f"Backup started on Home Assistant: {json.dumps(result, ensure_ascii=False)[:1000]}. "
                              "ha_system part=backups lists it when done.")
        if action != "restore":
            raise ValueError("action must be create or restore")
        backup_id = str(arguments.get("backup_id") or "")
        if not arguments.get("user_asked_restore") or not backup_id:
            return ToolResult.failure("A restore runs only when the user explicitly asked for it, naming the backup. "
                                      "Nothing was done.")
        if not context.interactive:
            return ToolResult.failure("A restore needs the user's confirmation; nobody can confirm in this run.")
        details = {"action": "restore", "backup_id": backup_id}
        if not await confirm(context, self.name, arguments, f"RESTORE Home Assistant backup {backup_id}",
                             "Home Assistant restarts and its current configuration is replaced by the backup's.",
                             details):
            audit(context, self.name, details, "denied", "not confirmed")
            return ToolResult.failure("The user did NOT confirm. Nothing was restored.")
        async with client.ws() as ws:
            info = await ws.call("backup/info")
            match = next((b for b in (info or {}).get("backups") or [] if b.get("backup_id") == backup_id), None)
            if match is None:
                return ToolResult.failure(f"no backup {backup_id} on Home Assistant")
            agents = list((match.get("agents") or {}).keys())
            params = {"backup_id": backup_id, **({"agent_id": agents[0]} if agents else {})}
            await ws.call("backup/restore", **params)
        audit(context, self.name, details, "ok", "restore started")
        return ToolResult(f"Restore of {backup_id} started: Home Assistant restarts.")
