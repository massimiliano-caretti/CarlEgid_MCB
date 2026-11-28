"""The home_safety_status tool."""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.home_safety import schemas as s
from engine.tools.home_safety.common import GROUP, monitor_of, owner_refusal, settings_of, status_text


class HomeSafetyStatusTool(Tool):
    name = "home_safety_status"
    group = GROUP
    read_only = True
    keyword_only = True
    owner_only = True
    description = ("Tells the state of HOME SAFETY on this computer: armed or not, each sense (incident sounds heard "
                   "by the microphone) and what it still needs, each alert path, and the last decisions (labels "
                   "only). Offline, reads only. Not a medical or certified safety device; it never calls emergency "
                   "numbers.")
    input_schema = s.STATUS_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        refusal = owner_refusal(context)
        if refusal:
            return ToolResult.failure(refusal, "refused")
        return ToolResult(status_text(monitor_of(context).status(settings_of(context))))
