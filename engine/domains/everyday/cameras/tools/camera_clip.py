"""The CameraClipTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import ffmpeg as ff
from engine.domains.everyday.cameras import tool_schemas as s
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _archive, _camera, _ffmpeg, _require, _store, _unknown, publish, settings_of,
)



class CameraClipTool(DomainTool):
    name = "camera_clip"
    group = GROUP
    description = ("Records a short clip from an RTSP / ONVIF camera with ffmpeg (MP4 or MKV, the stream copied "
                   "without re-encoding) into CarlEgid's camera archive and shows a copy in the chat's outputs. "
                   "Bounded by the cameras.clip_max_seconds setting: no continuous recording (for unattended motion "
                   "snapshots use camera_watch). Contacts the camera; needs ffmpeg (availability: see doctor / "
                   "capability discovery).")
    input_schema = s.CLIP_SCHEMA
    annotations = s.CAPTURE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        camera = _camera(context, str(arguments.get("camera") or ""))
        if camera is None:
            return _unknown(context, str(arguments.get("camera") or ""))
        problem = _require(context, "ffmpeg")
        if problem:
            return ToolResult.failure(problem)
        config = settings_of(context.services)
        seconds = float(arguments.get("seconds") or 10)
        if seconds <= 0 or seconds > config.clip_max_seconds:
            return ToolResult.failure(f"a clip lasts 1-{config.clip_max_seconds} s (cameras.clip_max_seconds); "
                                      "CarlEgid does not record continuously")
        path = _archive(context).media_path(camera.id, "clip", "mkv" if arguments.get("format") == "mkv" else "mp4")
        await context.status(f"Recording {seconds:.0f} s from {camera.name}")
        try:
            await ff.produce(ff.clip_args(_ffmpeg(), _store(context).stream_url(camera), path, seconds,
                                          config.rtsp_transport), path, seconds + config.capture_timeout_s)
        except ff.FfmpegError as exc:
            return ToolResult.failure(f"clip of {camera.name} failed: {exc}")
        item = _archive(context).add(camera.id, "clip", [path], source=camera.kind, data={"seconds": seconds})
        return ToolResult(f"Clip of {camera.name} ({seconds:.0f} s) saved [id {item.id}].", files=[publish(path, context)])
