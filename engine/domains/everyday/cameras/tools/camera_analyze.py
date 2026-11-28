"""The CameraAnalyzeTool tool."""

from __future__ import annotations

import json
from pathlib import Path

from engine.domains.everyday.cameras import vision
from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.archive import ArchiveItem
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    CLIP_EXTENSIONS, GROUP, IMAGE_EXTENSIONS, MAX_ANALYSED, _archive, _camera, _images_of,
    _require,
)



class CameraAnalyzeTool(DomainTool):
    name = "camera_analyze"
    group = GROUP
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = ("Describes snapshots / clips with a local Ollama vision model (categories only: a person, a "
                   "courier, a car; no face recognition, nobody named) and judges whether each is a real event or a "
                   "false alarm (shadows, leaves, rain...); the verdict is stored on the archive item. Give item ids, "
                   "a file path, or a camera / time range (the archive items not analysed yet); at most "
                   f"{MAX_ANALYSED} per call, a clip as 1-3 frames (needs ffmpeg). Fails when no local vision model "
                   "is available: cloud models are refused.")
    input_schema = s.ANALYZE_SCHEMA
    annotations = s.ANALYZE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        archive = _archive(context)
        focus = str(arguments.get("focus") or "")
        targets: list[tuple[ArchiveItem | None, Path]] = []
        for item_id in arguments.get("item_ids") or []:
            item = archive.get(str(item_id))
            if item is None:
                return ToolResult.failure(f"no archive item {item_id}")
            targets += [(item, Path(f)) for f in item.files[:1]]
        if arguments.get("path"):
            path = self.target_paths(arguments, context)[0]
            if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS + CLIP_EXTENSIONS:
                return ToolResult.failure(f"{path.name}: give a JPEG / PNG image or an MP4 / MKV / MOV clip")
            targets.append((archive.find_by_file(path), path))
        if not targets and (arguments.get("since") or arguments.get("camera")):
            camera = _camera(context, str(arguments.get("camera") or ""))
            items = archive.search("", camera.id if camera else "", "", str(arguments.get("since") or ""),
                                   str(arguments.get("until") or ""), limit=200)
            targets = [(i, Path(i.files[0])) for i in items if i.files and not i.description and not i.trashed]
        if not targets:
            return ToolResult.failure("nothing to analyse: give item_ids, a path, or a camera / time range")
        if any(p.suffix.lower() in CLIP_EXTENSIONS for _, p in targets):
            problem = _require(context, "ffmpeg")
            if problem:
                return ToolResult.failure(problem)
        lines, skipped = [], max(0, len(targets) - MAX_ANALYSED)
        for item, path in targets[:MAX_ANALYSED]:
            if not path.exists():
                lines.append(f"- {path.name}: file not found (moved to the trash?)")
                continue
            try:
                verdict = await vision.analyse(context.services, await _images_of(context, path), focus)
            except vision.LocalVisionUnavailable as exc:
                return ToolResult.failure(str(exc))
            except ValueError:
                lines.append(f"- {path.name}: no frame could be read")
                continue
            if item is not None:
                archive.update(item.id, description=verdict.description, subjects=verdict.subjects,
                               relevant=verdict.relevant, data={**item.data, "false_alarm": verdict.false_alarm,
                                                                 "vision_model": verdict.model})
            lines.append(f"- {item.time + ' ' if item else ''}{path.name}: "
                         + json.dumps(verdict.to_dict(), ensure_ascii=False))
        more = f"\n{skipped} more not analysed in this call (at most {MAX_ANALYSED})." if skipped else ""
        return ToolResult("Local vision analysis (no face recognition):\n" + "\n".join(lines) + more)
