"""The home_safety_arm tool."""

from __future__ import annotations

from engine.assistant.home_safety import monitor
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.home_safety import schemas as s
from engine.tools.home_safety.common import (
    GROUP, OFF, follow_streams, monitor_of, owner_refusal, settings_of, status_text,
)


class HomeSafetyArmTool(Tool):
    name = "home_safety_arm"
    group = GROUP
    keyword_only = True
    owner_only = True
    description = ("ARMS home safety: from now the senses switched on in home_safety.* (incident sounds, falls and "
                   "the long lie from the skeleton, the voice check after a fall, the distress phrase or gesture, "
                   "intrusion, two-skeleton aggression) are read as safety signals and every "
                   "decision is logged as labels on this computer. away=true when the home is empty (intrusion is "
                   "read only then). The owner confirms. No alert leaves the computer yet (the contacts are not "
                   "chosen); never an emergency call.")
    input_schema = s.ARM_SCHEMA
    annotations = s.ARMING

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                                     # arms a safety watch: always asks (as Blink arming, D64)

    def permission_summary(self, arguments: dict) -> str:
        where = ", the home empty (intrusion watched)" if arguments.get("away") is True else ""
        return f"ARM home safety (the senses switched on watched{where}, decisions logged on this computer)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        refusal = owner_refusal(context)
        if refusal:
            return ToolResult.failure(refusal, "refused")
        settings = settings_of(context)
        if not monitor.enabled(settings):
            return ToolResult.failure(OFF)
        status = monitor_of(context).arm(settings, True, "owner", away=arguments.get("away") is True)
        follow_streams(context.services, True)
        return ToolResult("Armed.\n" + status_text(status))
