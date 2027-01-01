"""The CameraMotionTool tool."""

from __future__ import annotations

import json

from engine.domains.everyday.cameras import ffmpeg as ff
from engine.domains.everyday.cameras import motion as motion_check
from engine.domains.everyday.cameras import onvif
from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.store import masked
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _camera, _ffmpeg, _require, _store, _unknown, settings_of,
)



class CameraMotionTool(DomainTool):
    name = "camera_motion"
    group = GROUP
    read_only = True
    description = ("Checks a camera for motion now, saving nothing: method frames compares small grey frames of the "
                   "RTSP stream (ffmpeg, 2 per second; share of changed pixels against cameras.motion_threshold, a "
                   "whole-picture change such as lights is flagged, not counted); method onvif reads the camera's own "
                   "ONVIF motion events. Returns JSON (score / motion / pairs, or the last motion events). Contacts "
                   "the camera. For hours of unattended checks use camera_watch.")
    input_schema = s.MOTION_SCHEMA
    annotations = s.MOTION_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        camera = _camera(context, str(arguments.get("camera") or ""))
        if camera is None:
            return _unknown(context, str(arguments.get("camera") or ""))
        config = settings_of(context.services)
        seconds = max(1.0, min(float(arguments.get("seconds") or 3), 30.0))
        if arguments.get("method") == "onvif":
            if not camera.onvif_url:
                return ToolResult.failure(f"{camera.name} has no ONVIF address: use method 'frames'.")
            user, password = _store(context).credentials(camera.id)
            try:
                events = await onvif.OnvifClient(camera.onvif_url, user, password).pull_events(int(seconds))
            except onvif.OnvifError as exc:
                return ToolResult.failure(masked(str(exc)))
            moving = [e for e in events if e["motion"] is not None]
            state = any(e["motion"] for e in moving)
            return ToolResult(json.dumps({"camera": camera.name, "method": "onvif", "motion": state if moving else None,
                                          "events": moving[-10:]}, ensure_ascii=False, indent=1))
        problem = _require(context, "ffmpeg")
        if problem:
            return ToolResult.failure(problem)
        fps = 2.0
        try:
            raw = await ff.run(ff.gray_args(_ffmpeg(), _store(context).stream_url(camera), max(3, int(seconds * fps)),
                                            fps, config.rtsp_transport), seconds + config.capture_timeout_s)
        except ff.FfmpegError as exc:
            return ToolResult.failure(f"motion check of {camera.name} failed: {exc}")
        result = motion_check.check(ff.split_frames(raw), config.motion_threshold)
        return ToolResult(json.dumps({"camera": camera.name, "method": "frames", "threshold": config.motion_threshold,
                                      **result.to_dict()}, indent=1))
