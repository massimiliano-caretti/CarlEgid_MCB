"""The HATroubleshootTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.homeassistant.access import load_home
from engine.domains.everyday.homeassistant.client import HAError
from engine.tools.framework.base import ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, MAX_OUTPUT


# --------------------------------------------------------------------------- #
# Troubleshooting, templates, system, backups, dashboards, files
# --------------------------------------------------------------------------- #

class HATroubleshootTool(HATool):
    name = "ha_troubleshoot"
    read_only = True
    owner_tool = True
    description = ("Home Assistant troubleshooting, read only: errors and warnings of the log (filter by integration "
                   "or text), unavailable entities, automations whose recorded runs failed, repair issues, the config "
                   "check. System versions and add-ons: ha_system.")
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "topic": {"type": "string", "enum": ["all", "logs", "unavailable", "automations", "repairs", "config"],
                  "default": "all", "description": "What to look at"},
        "integration": {"type": "string", "description": "only this integration / text (e.g. zha, mqtt)"}},
        "required": []}

    async def act(self, client, session, arguments, context):
        topic = str(arguments.get("topic") or "all")
        needle = str(arguments.get("integration") or "").lower()
        lines: list[str] = []
        async with client.ws() as ws:
            if topic in ("all", "logs"):
                try:
                    entries = await ws.call("system_log/list")
                except HAError:
                    entries = None
                if entries is not None:
                    chosen = [e for e in entries if str(e.get("level")) in ("ERROR", "CRITICAL", "WARNING")
                              and (not needle or needle in json.dumps(e).lower())]
                    lines.append(f"Log: {len(chosen)} errors / warnings" + (f" about {needle}" if needle else ""))
                    for e in chosen[:40]:
                        message = " ".join(map(str, e.get("message") or []))[:300]
                        lines.append(f"- {e.get('level')} {e.get('name')} x{e.get('count', 1)}: {message}")
                else:
                    text = await client.error_log()
                    chosen = [line for line in text.splitlines() if (" ERROR " in line or " WARNING " in line)
                              and (not needle or needle in line.lower())]
                    lines.append(f"Log: {len(chosen)} error / warning lines")
                    lines += [f"- {line[:300]}" for line in chosen[-40:]]
            if topic in ("all", "automations"):
                try:
                    traces = await ws.call("trace/list", domain="automation")
                except HAError:
                    traces = []
                failed = [t for t in traces or [] if t.get("error") or t.get("script_execution") in ("error", "failed")]
                lines.append(f"Automation runs that failed: {len(failed)}")
                for trace in failed[:30]:
                    lines.append(f"- automation {trace.get('item_id')} at {(trace.get('timestamp') or {}).get('start')}: "
                                 f"{trace.get('error') or trace.get('script_execution')} (last step "
                                 f"{trace.get('last_step')})")
            if topic in ("all", "repairs"):
                try:
                    issues = (await ws.call("repairs/list_issues") or {}).get("issues") or []
                except HAError:
                    issues = []
                lines.append(f"Repair issues: {len(issues)}")
                lines += [f"- {i.get('domain')}: {i.get('issue_id')} ({i.get('severity')})"
                          + (f" {i.get('translation_key')}" if i.get("translation_key") else "") for i in issues[:30]]
        if topic in ("all", "unavailable"):
            home = await load_home(client)
            gone = [e for e in home.unavailable() if not needle or needle in e.entity_id or needle in e.device.lower()]
            lines.append(f"Unavailable / unknown entities: {len(gone)}")
            lines += [f"- {e.entity_id} \"{e.name}\" [{e.area}] since {e.last_changed[:19]}" for e in gone[:80]]
        if topic in ("all", "config"):
            lines.append(f"Config check: {json.dumps(await client.check_config(), ensure_ascii=False)[:1500]}")
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
