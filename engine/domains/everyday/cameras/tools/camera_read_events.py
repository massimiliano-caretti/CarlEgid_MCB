"""The CameraReadEventsTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.cameras import onvif
from engine.domains.everyday.cameras import tool_schemas as s
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP,
)



class CameraReadEventsTool(DomainTool):
    name = "camera_read_events"
    group = GROUP
    read_only = True
    path_scope = PATH_SCOPE_READ
    description = ("Reads an ONVIF event XML file (a saved PullMessages answer, notification or log) offline: returns "
                   "JSON with the number of events, of motion events, and the first 100 events (time, topic, "
                   "operation, source, data, motion true / false or null when not about motion). To ask a camera for "
                   "its live events use camera_motion method onvif.")
    input_schema = s.READ_EVENTS_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = self.target_paths(arguments, context)[0]
        try:
            events = onvif.parse_events(path.read_bytes())
        except (OSError, onvif.OnvifError) as exc:
            return ToolResult.failure(f"{path.name}: {exc}")
        motion = [e for e in events if e["motion"] is not None]
        return ToolResult(json.dumps({"events": len(events), "motion_events": len(motion),
                                      "items": events[:100]}, ensure_ascii=False, indent=1))
