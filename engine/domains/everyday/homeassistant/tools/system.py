"""The HASystemTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.homeassistant.client import HAError
from engine.tools.framework.base import ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, MAX_OUTPUT


class HASystemTool(HATool):
    name = "ha_system"
    read_only = True
    owner_tool = True
    description = ("Home Assistant system information, read only: version and configuration, the backups list, and "
                   "on HA OS / Supervised installations the Supervisor's core, OS, host and add-ons (with available "
                   "updates). Problems and logs: ha_troubleshoot; create / restore a backup: ha_backup.")
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "part": {"type": "string", "enum": ["all", "config", "backups", "supervisor", "addons"], "default": "all",
                 "description": "Which part to read"}}, "required": []}

    async def act(self, client, session, arguments, context):
        part = str(arguments.get("part") or "all")
        lines = []
        if part in ("all", "config"):
            info = await client.config()
            lines.append(f"Home Assistant {info.get('version')} \"{info.get('location_name')}\", state "
                         f"{info.get('state', '?')}, {len(info.get('components') or [])} components loaded, config "
                         f"dir {info.get('config_dir', '?')}, safe mode {info.get('safe_mode', False)}")
        async with client.ws() as ws:
            supervised = True
            if part in ("all", "supervisor", "addons"):
                for endpoint in (("/core/info", "/os/info", "/host/info", "/supervisor/info") if part != "addons" else ()):
                    try:
                        data = await ws.call("supervisor/api", endpoint=endpoint, method="get")
                    except HAError as exc:
                        if exc.code in ("unknown_command", "not_found"):
                            supervised = False
                            break
                        raise
                    keep = {k: v for k, v in (data or {}).items() if not isinstance(v, (dict, list))}
                    lines.append(f"Supervisor {endpoint}: " + json.dumps(keep, ensure_ascii=False)[:800])
                if supervised and part in ("all", "addons"):
                    try:
                        data = await ws.call("supervisor/api", endpoint="/addons", method="get")
                        addons = (data or {}).get("addons") or []
                        lines.append(f"Add-ons ({len(addons)}): " + ", ".join(
                            f"{a.get('name')} {a.get('version')} [{a.get('state')}]"
                            + (" UPDATE AVAILABLE" if a.get("update_available") else "") for a in addons))
                    except HAError as exc:
                        supervised = exc.code not in ("unknown_command", "not_found")
                if not supervised:
                    lines.append("No Supervisor: this Home Assistant is not HA OS / Supervised (Container or Core), "
                                 "so add-ons and host information are not available.")
            if part in ("all", "backups"):
                try:
                    info = await ws.call("backup/info")
                    backups = (info or {}).get("backups") or []
                    lines.append(f"Backups ({len(backups)}):")
                    for b in sorted(backups, key=lambda b: str(b.get("date")), reverse=True)[:40]:
                        size = b.get("size") or sum((a or {}).get("size", 0) for a in (b.get("agents") or {}).values())
                        lines.append(f"- {b.get('backup_id')} \"{b.get('name')}\" {b.get('date')} "
                                     f"{size / 1048576 if isinstance(size, (int, float)) else size:.1f} MB")
                except HAError as exc:
                    lines.append(f"Backups not available: {exc}")
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
