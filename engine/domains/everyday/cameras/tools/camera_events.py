"""The CameraEventsTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import tool_schemas as s
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _archive, _camera, _item_line,
)



class CameraEventsTool(DomainTool):
    name = "camera_events"
    group = GROUP
    read_only = True
    description = ("Searches CarlEgid's local camera archive (snapshots, clips, motion snapshots) by words, camera, "
                   "kind and time range; newest first, one line per item with its id, files and the description "
                   "written by camera_analyze (items not analysed yet are counted). Offline, reads only. To take a "
                   "new picture use camera_snapshot; to write the log to a file use camera_export.")
    input_schema = s.EVENTS_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        camera = arguments.get("camera") or ""
        if camera:
            found = _camera(context, camera)
            camera = found.id if found else camera
        items = _archive(context).search(arguments.get("text") or "", camera, arguments.get("kind") or "",
                                         arguments.get("since") or "", arguments.get("until") or "",
                                         bool(arguments.get("relevant_only")), int(arguments.get("limit") or 30))
        if not items:
            return ToolResult("No archived camera item matches.")
        unanalysed = sum(1 for i in items if not i.description)
        note = f"\n{unanalysed} items are not analysed yet (camera_analyze)." if unanalysed else ""
        return ToolResult(f"{len(items)} items:\n" + "\n".join(_item_line(i) for i in items) + note)
