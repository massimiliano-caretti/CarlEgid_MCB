"""The SpaceOnlineTool tool."""

from __future__ import annotations

import json


from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.engineering.mechanics.main_tools import _clean

from engine.domains.engineering.astronautics.tools.common import MAX_RESULT_CHARS
from engine.domains.engineering.astronautics.tools import common as _common_module   # patched names: read at call time
from engine.core.service_views import SettingsView


def _service(key: str):
    from engine.domains.engineering.astronautics.agent import CELESTRAK, LAUNCH_LIBRARY

    return {"celestrak": CELESTRAK, "launch_library": LAUNCH_LIBRARY}[key]


async def fetch(url: str, max_bytes: int) -> str:
    """A public document (bounded size and time), through the Astronomy agent's fetcher."""
    from engine.domains.science.astronomy import fetch_text

    return await fetch_text(url, max_bytes, "CarlEgid/1.0 (local assistant; astronautics data)")


class SpaceOnlineTool(DomainTool):
    name = "space_online"
    group = "science"
    read_only = True                    # reads public data; nothing about the user is sent
    description = (
        "Current public space data fetched over the network (through CarlEgid's online-access check): action tle = "
        "parsed element sets from CelesTrak for a satellite or a CelesTrak group; action launches = upcoming "
        "launches from The Space Devs' Launch Library 2 (name, date, status, provider, pad, mission). Cite the "
        "source and the time of the data. Offline elements from a file: space_read.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["tle", "launches"], "description": "What to fetch"},
        "satellite": {"type": ["string", "integer"], "description": "tle: NORAD number or a known name (iss, "
                                                                    "hubble, tiangong...); the ISS when absent"},
        "group": {"type": "string", "description": "tle: a CelesTrak group instead (stations, starlink, gps-ops, "
                                                   "galileo, active, weather...)"},
        "limit": {"type": "integer", "description": "launches: how many (clamped to 1-30)",
                  "default": 10}}, "required": ["action"]}
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.domains.science.astronomy import AstronomyError

        options = _common_module._settings(context.services)
        limit_bytes = int(options.max_online_kb) * 1024
        action = str(arguments.get("action") or "")
        try:
            if action == "tle":
                group = str(arguments.get("group") or "").strip().lower()
                if group and not group.replace("-", "").replace("_", "").isalnum():
                    return ToolResult.failure("group: a CelesTrak group name such as stations, starlink, gps-ops")
                what = f"orbital elements of the group {group}" if group else \
                    f"orbital elements of {arguments.get('satellite') or 'the ISS'}"
                refusal = await online.ensure_online(context, _service("celestrak"), what)
                if refusal:
                    return ToolResult.failure(refusal)
                if group:
                    text = await fetch(options.tle_group_url.format(group=group), limit_bytes)
                else:
                    from engine.domains.science.astronomy import fetch_tle, norad_number

                    services: SettingsView = context.services
                    text = await fetch_tle(services.settings, norad_number(arguments.get("satellite")))
                from engine.domains.engineering.astronautics.formats import parse_tle

                sats = parse_tle(text)
                shown = sats[:40]
                return ToolResult(f"CelesTrak element sets ({len(sats)}; source celestrak.org, fetched now):\n" +
                                  truncate(json.dumps(_clean(shown), ensure_ascii=False), MAX_RESULT_CHARS) +
                                  ("\n(first 40 shown)" if len(sats) > 40 else "") +
                                  "\nRaw TLE (for propagate / ground_track tle=):\n" +
                                  truncate("\n".join(text.strip().splitlines()[:9]), 2000))
            if action == "launches":
                count = max(1, min(30, int(arguments.get("limit") or 10)))
                refusal = await online.ensure_online(context, _service("launch_library"),
                                                     f"the next {count} launches")
                if refusal:
                    return ToolResult.failure(refusal)
                data = json.loads(await fetch(options.launch_library_url.format(limit=count), limit_bytes))
                rows = []
                for item in (data.get("results") or [])[:count]:
                    rows.append({"name": item.get("name"), "net_utc": item.get("net"),
                                 "status": (item.get("status") or {}).get("abbrev") or (item.get("status") or {})
                                 .get("name"),
                                 "provider": item.get("lsp_name") or (item.get("launch_service_provider") or {})
                                 .get("name"),
                                 "pad": item.get("location") or ((item.get("pad") or {}).get("location") or {})
                                 .get("name"),
                                 "mission": item.get("mission") if isinstance(item.get("mission"), str) else
                                 (item.get("mission") or {}).get("name")})
                return ToolResult("Upcoming launches (The Space Devs Launch Library 2, fetched now; dates are "
                                  "'no earlier than' and change often):\n" +
                                  json.dumps(rows, ensure_ascii=False, indent=1))
        except (AstronomyError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"online data not read: {exc}")
        except Exception as exc:                                  # network errors
            return ToolResult.failure(f"online data not read: {type(exc).__name__}: {exc}")
        return ToolResult.failure("action: tle or launches")
