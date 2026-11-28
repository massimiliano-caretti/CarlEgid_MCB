"""The home_safety_events tool."""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.home_safety import schemas as s
from engine.tools.home_safety.common import GROUP, event_line, monitor_of, owner_refusal, settings_of

MAX_READ = 2000


class HomeSafetyEventsTool(Tool):
    name = "home_safety_events"
    group = GROUP
    read_only = True
    keyword_only = True
    owner_only = True
    description = ("Lists the decisions home safety logged on this computer, newest first: suspicions, alarms, "
                   "repeats inside the cooldown, signals dismissed (too weak, or weighed down by a TV / music), "
                   "arming and test alerts. Labels and scores only, never a sound or an image. Offline, reads only.")
    input_schema = s.EVENTS_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        refusal = owner_refusal(context)
        if refusal:
            return ToolResult.failure(refusal, "refused")
        limit = max(1, min(200, int(arguments.get("limit") or 20)))
        wanted = str(arguments.get("decision") or "")
        rows = monitor_of(context).events(settings_of(context), limit=MAX_READ)
        rows = [row for row in rows if not wanted or row.get("decision") == wanted][:limit]
        if not rows:
            return ToolResult("No home-safety decision is logged" + (f" of kind {wanted}." if wanted else "."))
        return ToolResult(f"{len(rows)} decisions, newest first:\n" + "\n".join(event_line(row) for row in rows))
