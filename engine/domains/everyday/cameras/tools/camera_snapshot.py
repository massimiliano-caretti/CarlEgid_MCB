"""The CameraSnapshotTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import ffmpeg as ff
from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.modules import CameraModuleError, module_snapshot
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _archive, _camera, _grab, _require, _store, _unknown, publish,
)



class CameraSnapshotTool(DomainTool):
    name = "camera_snapshot"
    group = GROUP
    description = ("Takes a new snapshot (JPEG or PNG) from a camera: one frame of its RTSP stream grabbed by ffmpeg, "
                   "or the snapshot of an available camera module; saves it as a new file in CarlEgid's camera "
                   "archive and shows a copy in the chat's outputs, with the archive item id. Contacts the camera; "
                   "needs ffmpeg for RTSP cameras (availability: see doctor / capability discovery). Blink cameras: "
                   "blink_snapshot; video: camera_clip.")
    input_schema = s.SNAPSHOT_SCHEMA
    annotations = s.CAPTURE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = str(arguments.get("camera") or "")
        camera = _camera(context, name)
        archive = _archive(context)
        extension = "png" if arguments.get("format") == "png" else "jpg"
        if camera is None:                          # a camera of another module (e.g. Home Assistant)
            try:
                found = await module_snapshot(context, name, archive.media_path(name, "snapshot", extension))
            except CameraModuleError as exc:
                return ToolResult.failure(str(exc))
            if found is None:
                return _unknown(context, name)
            module, path = found
            item = archive.add(name, "snapshot", [path], source=module.key)
            return ToolResult(f"Snapshot of {name} ({module.label}) saved [id {item.id}].",
                              files=[publish(path, context)])
        problem = _require(context, "ffmpeg")
        if problem:
            return ToolResult.failure(problem)
        if not camera.rtsp_url:
            return ToolResult.failure(f"{camera.name} has no stream URL: add rtsp_url with camera_configure.")
        path = archive.media_path(camera.id, "snapshot", extension)
        try:
            await _grab(context, _store(context).stream_url(camera), path)
        except ff.FfmpegError as exc:
            return ToolResult.failure(f"snapshot of {camera.name} failed: {exc}")
        item = archive.add(camera.id, "snapshot", [path], source=camera.kind)
        return ToolResult(f"Snapshot of {camera.name} saved [id {item.id}] (computed by ffmpeg).",
                          files=[publish(path, context)])
