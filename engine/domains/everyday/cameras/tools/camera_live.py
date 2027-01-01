"""The CameraLiveTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import tool_schemas as s
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _camera, _require, _unknown, settings_of,
)



class CameraLiveTool(DomainTool):
    name = "camera_live"
    group = GROUP
    read_only = True
    description = ("Gives the link of a camera's live view in CarlEgid's web interface (MJPEG made by ffmpeg when the "
                   "link is opened, stopping after the cameras.live_max_minutes setting). The call itself contacts no "
                   "camera and records nothing; needs ffmpeg (availability: see doctor / capability discovery). For "
                   "a still picture use camera_snapshot.")
    input_schema = s.LIVE_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        camera = _camera(context, str(arguments.get("camera") or ""))
        if camera is None:
            return _unknown(context, str(arguments.get("camera") or ""))
        problem = _require(context, "ffmpeg")
        if problem:
            return ToolResult.failure(problem)
        minutes = settings_of(context.services).live_max_minutes
        return ToolResult(f"Live view of {camera.name}: /api/cameras/{camera.id}/live (opens in the browser, stops "
                          f"after {minutes} minutes; also from the /cameras command).")
