"""The CameraPtzTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import onvif
from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.store import masked
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _camera, _store, _unknown,
)



class CameraPtzTool(DomainTool):
    name = "camera_ptz"
    group = GROUP
    description = ("Moves a PTZ camera through ONVIF on the local network: a continuous pan / tilt / zoom move at "
                   "speeds -1..1 for a few seconds, then stop, or a jump to a preset; uses the camera's first PTZ "
                   "profile. Needs the camera's ONVIF address (camera_configure). Moves real hardware: the user "
                   "confirms every call, even with full access.")
    input_schema = s.PTZ_SCHEMA
    annotations = s.PTZ_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                                     # moves real hardware: asks even with full access (D64)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        camera = _camera(context, str(arguments.get("camera") or ""))
        if camera is None:
            return _unknown(context, str(arguments.get("camera") or ""))
        if not camera.onvif_url:
            return ToolResult.failure(f"{camera.name} has no ONVIF address: PTZ needs ONVIF.")
        user, password = _store(context).credentials(camera.id)
        client = onvif.OnvifClient(camera.onvif_url, user, password)
        try:
            profiles = [p for p in await client.profiles() if p.ptz]
            if not profiles:
                return ToolResult.failure(f"{camera.name} has no PTZ.")
            if arguments.get("preset"):
                await client.goto_preset(profiles[0].token, str(arguments["preset"]))
                return ToolResult(f"{camera.name} moved to preset {arguments['preset']}.")
            await client.ptz_move(profiles[0].token, float(arguments.get("pan") or 0), float(arguments.get("tilt") or 0),
                                  float(arguments.get("zoom") or 0), float(arguments.get("seconds") or 0.5))
        except onvif.OnvifError as exc:
            return ToolResult.failure(masked(str(exc)))
        return ToolResult(f"{camera.name} moved.")
