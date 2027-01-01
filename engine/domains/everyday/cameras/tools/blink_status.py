"""The BlinkStatusTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.blink import BlinkError
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP,
)

from engine.domains.everyday.cameras.tools.common import _blink_ready, _session


class BlinkStatusTool(DomainTool):
    name = "blink_status"
    group = GROUP
    read_only = True
    description = ("Reads the Blink sync modules (armed, online, local storage) and cameras (motion armed, battery, "
                   "temperature, Wi-Fi strength, last motion) from the Blink cloud as JSON. Online: needs blinkpy, a "
                   "Blink login (blink_login) and the user's OK to go online. RTSP / ONVIF cameras: camera_list.")
    input_schema = s.BLINK_STATUS_SCHEMA
    annotations = s.BLINK_STATUS_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        refusal = await _blink_ready(context, "read the cameras and sync modules")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            return ToolResult(json.dumps(await _session(context).status(), ensure_ascii=False, indent=1))
        except BlinkError as exc:
            return ToolResult.failure(str(exc))
