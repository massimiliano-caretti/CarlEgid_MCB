"""The CameraConfigureTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.cameras import onvif
from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.store import masked
from engine.domains.everyday.homeassistant.config import is_local_url
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _mask_args, _store,
)



class CameraConfigureTool(DomainTool):
    name = "camera_configure"
    group = GROUP
    description = ("Adds or updates (action add) or removes (action remove) a camera in CarlEgid's camera list: RTSP "
                   "URL and/or ONVIF address (local network only), user name and password (kept in CarlEgid's secret "
                   "store, never shown). With only an ONVIF address the camera is asked for its stream URL over the "
                   "LAN. Remove forgets the camera and its credentials; its archived media stay. Needs the user's "
                   "confirmation. To find ONVIF cameras first use camera_discover.")
    input_schema = s.CONFIGURE_SCHEMA
    operations = s.CONFIGURE_OPERATIONS
    operation_key = "action"
    annotations = s.CONFIGURE_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        return _mask_args(arguments, ("password",))

    def permission_summary(self, arguments: dict) -> str:
        return f"{arguments.get('action', 'add')} camera {arguments.get('name', '')}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = _store(context)
        name = str(arguments.get("name") or "").strip()
        if arguments.get("action") == "remove":
            removed = store.remove(name)
            return ToolResult(f"Camera {removed.name} removed (its archived media stay)." if removed
                              else f"No camera named {name!r}.", ok=removed is not None)
        rtsp_url, onvif_url = str(arguments.get("rtsp_url") or ""), str(arguments.get("onvif_url") or "")
        user, password = str(arguments.get("username") or ""), str(arguments.get("password") or "")
        ptz, note = bool(arguments.get("ptz")), ""
        if onvif_url and not is_local_url(onvif_url):
            # ONVIF requests carry the camera's credentials: they stay on the local network, like the services the
            # camera reports (onvif.lan_service)
            return ToolResult.failure(f"the ONVIF address {masked(onvif_url)} is not on the local network: ONVIF "
                                      "requests stay on the LAN. Give the camera's local address (192.168.x.x, "
                                      "10.x.x.x, name.local) or only its RTSP URL. Nothing was saved.")
        if onvif_url and not rtsp_url:              # ask the camera for its stream (local network)
            try:
                client = onvif.OnvifClient(onvif_url, user, password)
                profiles = await client.profiles()
                if profiles:
                    rtsp_url = await client.stream_uri(profiles[0].token)
                    ptz = ptz or profiles[0].ptz
            except onvif.OnvifError as exc:
                note = f" The camera did not give its stream address ({masked(str(exc))}): add rtsp_url."
        try:
            camera = store.add(name, kind="onvif" if onvif_url else "rtsp", rtsp_url=rtsp_url, onvif_url=onvif_url,
                               ptz=ptz, place=str(arguments.get("place") or ""), username=user, password=password)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult("Camera saved: " + json.dumps(camera.public(store.has_credentials(camera.id)),
                                                        ensure_ascii=False) + note)
