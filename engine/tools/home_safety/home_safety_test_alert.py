"""The home_safety_test_alert tool."""

from __future__ import annotations

from engine.assistant.home_safety import monitor
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.home_safety import schemas as s
from engine.tools.home_safety.common import GROUP, OFF, monitor_of, owner_refusal, settings_of


class HomeSafetyTestAlertTool(Tool):
    name = "home_safety_test_alert"
    group = GROUP
    keyword_only = True
    owner_only = True
    description = ("Tests the home-safety alert path end to end and logs the test. Today the path is a stub: nothing "
                   "is sent anywhere until the owner chooses the contacts, and it never calls emergency numbers.")
    input_schema = s.TEST_ALERT_SCHEMA
    annotations = s.TEST_ALERT

    def permission_summary(self, arguments: dict) -> str:
        return "Test the home-safety alert path (nothing leaves this computer)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        refusal = owner_refusal(context)
        if refusal:
            return ToolResult.failure(refusal, "refused")
        settings = settings_of(context)
        if not monitor.enabled(settings):
            return ToolResult.failure(OFF)
        outcome = monitor_of(context).test_alert(settings, "owner")
        paths = ", ".join(f"{path['name']} {'on' if path['on'] else 'off'}" for path in outcome["paths"])
        return ToolResult(f"Test alert: {outcome['message']}. Nothing was sent. Paths: {paths}. The test is logged.")
