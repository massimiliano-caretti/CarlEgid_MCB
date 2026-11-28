"""The HAOverviewTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.homeassistant.access import load_home
from engine.tools.framework.base import ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, MAX_OUTPUT


class HAOverviewTool(HATool):
    name = "ha_overview"
    read_only = True
    description = ("Home Assistant overview: version (owner), areas with their entities per domain, unavailable "
                   "entities, optionally the devices (up to 200) and the services of a domain with their fields. Read "
                   "only. A network user sees only their own areas. Current state of named devices: ha_state.")
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "services_of": {"type": "string", "description": "a domain (light, climate, notify...) to list its services"},
        "devices": {"type": "boolean", "default": False, "description": "list the devices with their area"}},
        "required": []}

    async def act(self, client, session, arguments, context):
        home = await load_home(client, session.access)
        lines = []
        if session.access is None:
            info = await client.config()
            lines.append(f"Home Assistant {info.get('version', '?')} \"{info.get('location_name', '')}\", time zone "
                         f"{info.get('time_zone', '?')}, units {json.dumps(info.get('unit_system') or {})}")
        lines.append(f"{len(home.entities)} entities in {len(home.areas)} areas:")
        lines += home.area_summary()
        if arguments.get("devices"):
            for device_id, device in list(home.devices.items())[:200]:
                area = home.areas.get(str(device.get("area_id") or ""), "")
                lines.append(f"device {device.get('name_by_user') or device.get('name')} "
                             f"({device.get('manufacturer', '')} {device.get('model', '')}) [{area}]")
        unavailable = home.unavailable()
        if unavailable:
            lines.append(f"Unavailable / unknown ({len(unavailable)}): "
                         + ", ".join(e.entity_id for e in unavailable[:80]))
        domain = str(arguments.get("services_of") or "").strip()
        if domain:
            listing = {item.get("domain"): item.get("services") or {} for item in await client.services()}
            if domain not in listing:
                lines.append(f"No services for the domain {domain}. Domains: {', '.join(sorted(listing))[:2000]}")
            else:
                for service, spec in sorted(listing[domain].items()):
                    fields = ", ".join(sorted((spec or {}).get("fields") or {}))
                    lines.append(f"{domain}.{service}" + (f" (fields: {fields})" if fields else ""))
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
