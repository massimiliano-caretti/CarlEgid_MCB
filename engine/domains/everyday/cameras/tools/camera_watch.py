"""The CameraWatchTool tool."""

from __future__ import annotations

import json
import time

from engine.domains.everyday.cameras import ffmpeg as ff
from engine.domains.everyday.cameras import motion as motion_check
from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.archive import CameraArchive
from engine.domains.everyday.cameras.store import CameraStore
from engine.core.i18n import msg
from engine.core.service_views import MediaBackends
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _ffmpeg, _require, _store, _unknown, settings_of,
)



def _skeleton_streams(started, services: MediaBackends, cameras) -> dict:
    """Home safety's skeleton streams on the watched cameras (HS2): {} unless home_safety is on, armed, sense_pose."""
    if getattr(getattr(services.settings, "home_safety", None), "enabled", False) is not True:
        return {}
    from engine.assistant.home_safety import pose_streams

    keys = pose_streams.attach_watch(started, services, cameras)
    return {"home_safety_skeleton_streams": len(keys)} if keys else {}


class CameraWatchTool(DomainTool):
    name = "camera_watch"
    group = GROUP
    description = ("Unattended watch of RTSP / ONVIF cameras for a few hours (e.g. tonight): at every interval a local "
                   "frame-difference motion check of each camera; on motion ONE snapshot goes to CarlEgid's camera "
                   "archive (kind 'motion', at most cameras.watch_max_snapshots_per_hour per camera), to be read "
                   "later with camera_events / camera_analyze. Actions start (the user confirms every start) | "
                   "status | stop. No video is recorded and nothing is sent off this computer; a watch ends at its "
                   "end time, on stop, or when CarlEgid stops (not resumed). Needs ffmpeg (availability: see doctor "
                   "/ capability discovery).")
    input_schema = s.WATCH_SCHEMA
    operations = s.WATCH_OPERATIONS
    operation_key = "action"
    annotations = s.WATCH_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "start"

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "start"      # hours of unattended capture: asked every time

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "start":
            names = ", ".join(str(c) for c in arguments.get("cameras") or []) or "RTSP"
            return msg("Watch {cameras} for {hours} h: motion snapshots into the camera archive (no video, nothing "
                       "sent out)", cameras=names, hours=arguments.get("hours") or "?")
        return msg("Camera watch: {action}", action=arguments.get("action", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cameras import watch

        action = str(arguments.get("action") or "")
        if action == "status":
            return ToolResult(json.dumps({"watches": watch.listing(),
                                          "note": "watches end when CarlEgid stops and are not resumed"},
                                         ensure_ascii=False, indent=1))
        if action == "stop":
            stopped = watch.stop(str(arguments.get("id") or ""))
            if stopped is None:
                return ToolResult.failure("no watch with that id: camera_watch status lists them")
            return ToolResult(json.dumps(stopped.public(), ensure_ascii=False, indent=1))
        if action != "start":
            return ToolResult.failure("action must be start, status or stop")
        problem = _require(context, "ffmpeg")
        if problem:
            return ToolResult.failure(problem)
        store = _store(context)
        wanted = [str(c) for c in arguments.get("cameras") or []]
        cameras = [store.get(n) for n in wanted] if wanted else [c for c in store.all() if c.rtsp_url]
        if wanted and None in cameras:
            return _unknown(context, wanted[cameras.index(None)])
        cameras = [c for c in cameras if c is not None]
        without = [c.name for c in cameras if not c.rtsp_url]
        if without:
            return ToolResult.failure(f"no stream URL for {', '.join(without)}: add rtsp_url with camera_configure")
        services = context.services
        config = settings_of(services)
        by_id = {c.id: c for c in cameras}

        async def check(camera_id: str) -> tuple[bool, float, bool]:
            url = CameraStore.for_services(services).stream_url(by_id[camera_id])
            raw = await ff.run(ff.gray_args(_ffmpeg(), url, 4, 2.0, config.rtsp_transport), 2 + config.capture_timeout_s)
            result = motion_check.check(ff.split_frames(raw), config.motion_threshold)
            return result.motion, result.score, result.global_change

        async def capture(camera_id: str, data: dict) -> str:
            camera = by_id[camera_id]
            archive = CameraArchive.for_services(services, context.user_id)   # his account's media
            path = archive.media_path(camera.id, "motion", "jpg")
            await ff.produce(ff.snapshot_args(_ffmpeg(), CameraStore.for_services(services).stream_url(camera), path,
                                              config.rtsp_transport), path, config.capture_timeout_s)
            item = archive.add(camera.id, "motion", [path], source=camera.kind, data=data).id
            if getattr(getattr(services.settings, "home_safety", None), "enabled", False) is True:
                from engine.assistant.home_safety import intrusion   # HS7: a person while the home is empty; off = untouched

                intrusion.after_motion(services, services.settings, services.settings.paths.data_dir, camera.id,
                                       item, path, time.time())
            return item

        try:
            started = watch.start([c.id for c in cameras], {c.id: c.name for c in cameras},
                                  float(arguments.get("hours") or 8), float(arguments.get("interval_s") or 30),
                                  config, check, capture)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        extra = _skeleton_streams(started, services, cameras)
        return ToolResult(json.dumps({**started.public(), **extra, "next": "camera_events kind=motion since the start, then "
                                      "camera_analyze to describe what was captured"}, ensure_ascii=False, indent=1))
