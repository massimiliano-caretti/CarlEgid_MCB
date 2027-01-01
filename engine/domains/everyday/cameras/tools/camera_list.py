"""The CameraListTool tool."""

from __future__ import annotations

import json
from pathlib import Path

from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.blink import BlinkSession
from engine.domains.everyday.cameras.modules import modules
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _store,
)
from engine.core.service_views import SettingsView



# --------------------------------------------------------------------------- #
# Main loop: simple local reads
# --------------------------------------------------------------------------- #

class CameraListTool(DomainTool):
    name = "camera_list"
    group = GROUP
    read_only = True
    description = ("Lists the security cameras added to CarlEgid (RTSP / ONVIF: name, URLs without credentials, PTZ, "
                   "place, credentials stored or not), the camera modules (Blink, Home Assistant) with their "
                   "availability, and whether a Blink login is saved. Offline: reads CarlEgid's own camera list. "
                   "For archived snapshots and clips use camera_events.")
    input_schema = s.LIST_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = _store(context)
        cameras = [c.public(store.has_credentials(c.id)) for c in store.all()]
        mods = [{"module": m.key, "label": m.label, "online": m.online,
                 "available": bool(m.available(context.services)), "note": m.note} for m in modules()]
        services: SettingsView = context.services
        blink = BlinkSession(Path(services.settings.paths.data_dir)).logged_in
        return ToolResult(json.dumps({"cameras": cameras, "modules": mods, "blink_logged_in": blink},
                                     ensure_ascii=False, indent=1))
