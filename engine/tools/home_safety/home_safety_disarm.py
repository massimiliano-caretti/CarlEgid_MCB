"""The home_safety_disarm tool."""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.home_safety import schemas as s
from engine.tools.home_safety.common import GROUP, follow_streams, monitor_of, owner_refusal, settings_of, status_text


class HomeSafetyDisarmTool(Tool):
    name = "home_safety_disarm"
    group = GROUP
    keyword_only = True
    owner_only = True
    description = ("DISARMS home safety: the signals are no longer read and nothing new is logged (the log stays, "
                   "within its retention). The owner confirms.")
    input_schema = s.DISARM_SCHEMA
    annotations = s.ARMING

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                                     # switches a safety watch off: always asks (D64)

    def permission_summary(self, arguments: dict) -> str:
        return "DISARM home safety"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        refusal = owner_refusal(context)
        if refusal:
            return ToolResult.failure(refusal, "refused")
        status = monitor_of(context).arm(settings_of(context), False, "owner")
        follow_streams(context.services, False)
        return ToolResult("Disarmed.\n" + status_text(status))
