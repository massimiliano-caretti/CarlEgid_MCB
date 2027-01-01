"""The CameraDiscoverTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.cameras import onvif
from engine.domains.everyday.cameras import tool_schemas as s
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, settings_of,
)



# --------------------------------------------------------------------------- #
# RTSP / ONVIF
# --------------------------------------------------------------------------- #

class CameraDiscoverTool(DomainTool):
    name = "camera_discover"
    group = GROUP
    read_only = True
    description = ("Finds ONVIF cameras on the local network: a WS-Discovery multicast probe, listening for the "
                   "cameras.discovery_timeout_s setting; nothing leaves the LAN. Returns each device's address, ONVIF "
                   "service addresses (xaddrs), name, hardware and location; add one with camera_configure. Cameras "
                   "without ONVIF are not found: they need their RTSP URL.")
    input_schema = s.DISCOVER_SCHEMA
    annotations = s.DISCOVER_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        config = settings_of(context.services)
        await context.status("ONVIF discovery on the local network")
        try:
            devices = await onvif.discover(float(config.discovery_timeout_s))
        except OSError as exc:
            return ToolResult.failure(f"discovery not possible on this network: {exc}")
        if not devices:
            return ToolResult("No ONVIF camera answered (cameras without ONVIF, or on another network, need their "
                              "RTSP URL: camera_configure).")
        return ToolResult(json.dumps(devices, ensure_ascii=False, indent=1))
