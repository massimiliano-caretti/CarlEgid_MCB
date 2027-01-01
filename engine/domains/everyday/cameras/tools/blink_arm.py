"""The BlinkArmTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.blink import BlinkError
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP,
)

from engine.domains.everyday.cameras.tools.common import _blink_ready, _session


class BlinkArmTool(DomainTool):
    name = "blink_arm"
    group = GROUP
    description = ("Arms or disarms Blink through its cloud: target system (every sync module, or the one named) or "
                   "camera (that camera's motion detection). Online: needs blinkpy, a Blink login and the user's OK "
                   "to go online; changes a security system, so the user confirms every call, even with full access.")
    input_schema = s.BLINK_ARM_SCHEMA
    annotations = s.BLINK_ARM_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                                     # arms / disarms a security system: always asks (D64)

    def permission_summary(self, arguments: dict) -> str:
        what = arguments.get("name") or "the whole Blink system"
        return f"{'ARM' if arguments.get('armed') else 'DISARM'} {what}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        armed = bool(arguments.get("armed"))
        refusal = await _blink_ready(context, ("arm" if armed else "disarm") + " Blink")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            done = await _session(context).arm(str(arguments.get("target") or "system"), armed,
                                               str(arguments.get("name") or ""))
        except BlinkError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"Blink: {done}.")
