"""
Space orientation tool: where the computer is.
"""

from __future__ import annotations

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import Presence


class LocateMeTool(Tool):
    name = "locate_me"
    read_only = True
    group = "web"
    # The public IP goes to two online services (ipwho.is, ipinfo.io, compared); Wi-Fi names via nmcli when installed.
    # Users connected from the network get only the approximate place and the time zone.
    description = (
        "Estimates where the computer is: geolocation of the public IP (online services), provider, time zone, system "
        "language, active and visible Wi-Fi networks. Use it when the user asks 'where are we?' or when weather, "
        "opening hours, shops or nearby services are needed."
    )
    input_schema = {"type": "object", "properties": {}, "required": []}
    harness_arguments: dict = {}                 # nothing to choose (engine/agents/loop/harness_announced.py)
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: Presence = context.services
        if context.restricted:
            # Users connected from the network: the approximate place only, never the owner's public IP, provider,
            # coordinates, active network or the Wi-Fi networks around the computer
            report = await services.location.current(force=False, include_wifi=False)
            return ToolResult(f"Estimated position of the computer: {report.short()}\n"
                              f"System time zone: {report.system_timezone or 'n/a'}")
        await context.status(msg("Collecting clues about the location"))
        report = await services.location.current(force=True, include_wifi=True)
        return ToolResult(report.detailed())
