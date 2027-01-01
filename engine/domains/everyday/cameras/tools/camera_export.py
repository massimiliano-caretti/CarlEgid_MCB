"""The CameraExportTool tool."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from engine.domains.everyday.cameras import ffmpeg as ff
from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.store import slug
from engine.storage.output_names import free_file
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    CLIP_EXTENSIONS, GROUP, _archive, _camera, _ffmpeg, _grab, _require, publish,
)



class CameraExportTool(DomainTool):
    name = "camera_export"
    group = GROUP
    description = ("Exports from CarlEgid's camera archive into new files in the chat's outputs folder: the event log "
                   "as CSV or JSON (filtered by camera, words, time range; oldest first), or one archived item as a "
                   "GIF (from a clip), a JPEG (a clip frame or a snapshot) or a copy of an MP4 clip. GIF and JPEG "
                   "are made by ffmpeg (availability: see doctor / capability discovery). Offline; nothing is "
                   "overwritten. To read the log in the chat use camera_events.")
    input_schema = s.EXPORT_SCHEMA
    operations = s.EXPORT_OPERATIONS
    operation_key = "format"
    annotations = s.EXPORT_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        archive = _archive(context)
        fmt = str(arguments.get("format") or "csv")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        if fmt in ("csv", "json"):
            camera = _camera(context, str(arguments.get("camera") or ""))
            items = archive.search(str(arguments.get("text") or ""), camera.id if camera else "", "",
                                   str(arguments.get("since") or ""), str(arguments.get("until") or ""), limit=100000)
            target = free_file(outputs, f"camera_events_{stamp}", f".{fmt}", mkdir=False)
            target.write_text(archive.export(list(reversed(items)), fmt), encoding="utf-8")
            return ToolResult(f"{len(items)} events exported to {target.name}.", files=[target])
        item = archive.get(str(arguments.get("item_id") or ""))
        if item is None or not item.files or not Path(item.files[0]).exists():
            return ToolResult.failure("give the item_id of an archived clip / snapshot whose file is still there")
        source = Path(item.files[0])
        if fmt == "mp4":
            if source.suffix.lower() != ".mp4":
                return ToolResult.failure("this item is not an MP4 clip")
            return ToolResult(f"Clip exported: {source.name}", files=[publish(source, context)])
        problem = _require(context, "ffmpeg")
        if problem:
            return ToolResult.failure(problem)
        # the camera name of an item can come from a cloud service or the model: one safe file-name component
        target = outputs / f"{slug(item.camera) or 'camera'}_{stamp}.{'gif' if fmt == 'gif' else 'jpg'}"
        try:
            if fmt == "gif":
                if source.suffix.lower() not in CLIP_EXTENSIONS:
                    return ToolResult.failure("a GIF is made from a clip")
                await ff.produce(ff.gif_args(_ffmpeg(), source, target), target, 120)
            else:
                await _grab(context, str(source), target, float(arguments.get("second") or 0)
                            if source.suffix.lower() in CLIP_EXTENSIONS else None)
        except ff.FfmpegError as exc:
            return ToolResult.failure(f"export failed: {exc}")
        return ToolResult(f"Exported {target.name} (ffmpeg).", files=[target])
