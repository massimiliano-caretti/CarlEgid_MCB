"""The HAStateTool tool."""

from __future__ import annotations


from engine.domains.everyday.homeassistant.access import load_home
from engine.domains.everyday.homeassistant.config import options
from engine.tools.framework.base import ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, MAX_OUTPUT, STRING_LIST
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# States and overview
# --------------------------------------------------------------------------- #

class HAStateTool(HATool):
    name = "ha_state"
    read_only = True
    description = ("Home Assistant: current state of devices by name in natural language (\"front door lock\", "
                   "\"luci del soggiorno\") or entity id, optionally in an area / domain; with no argument, the areas "
                   "and their entities. Read only; names that do not resolve are reported. To change a state: "
                   "ha_control; past states: ha_history.")
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "names": {**STRING_LIST, "description": "names or entity ids; empty = everything of the area / domain"},
        "area": {"type": "string", "description": "Only the entities of this area"},
        "domain": {"type": "string", "description": "light, sensor, climate, lock..."},
        "details": {"type": "boolean", "default": False, "description": "include the attributes"}}, "required": []}

    async def act(self, client, session, arguments, context):
        home = await load_home(client, session.access)
        names = [str(n) for n in arguments.get("names") or [] if str(n).strip()]
        area, domain = str(arguments.get("area") or ""), str(arguments.get("domain") or "")
        services: SettingsView = context.services
        limit = int(options(services.settings).max_states_listed or 300)
        if not names and not area and not domain:
            lines = ["Areas and entities:"] + home.area_summary()
            return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
        entities, problems = home.resolve_many(names, domain, area)
        if not names and not area and not entities:     # an unknown area is reported, never the whole home as ok
            # (review 2026-10-29)
            pool = [e for e in home.entities.values() if not domain or e.domain == domain]
            entities = sorted(pool, key=lambda e: e.entity_id)
        if not entities:
            return ToolResult.failure("; ".join(problems or ["nothing matches"]) + ". Ask the user which device they "
                                      "mean (ha_overview lists the areas).")
        lines = [e.line(bool(arguments.get("details"))) for e in entities[:limit]]
        if len(entities) > limit:
            lines.append(f"... {len(entities) - limit} more (narrow the area or domain)")
        lines += [f"NOT RESOLVED: {p}" for p in problems]
        if not lines:
            return ToolResult.failure("nothing matches; ask the user which device they mean (ha_overview lists areas)")
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))
