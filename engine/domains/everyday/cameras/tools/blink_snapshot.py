"""The BlinkSnapshotTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.blink import BlinkError
from engine.domains.everyday.cameras.store import slug
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _archive, publish,
)

from engine.domains.everyday.cameras.tools.common import _blink_ready, _session


class BlinkSnapshotTool(DomainTool):
    name = "blink_snapshot"
    group = GROUP
    description = ("Asks a Blink camera for a new snapshot through the Blink cloud, saves the JPEG in CarlEgid's camera "
                   "archive and shows a copy in the chat's outputs, with the archive item id. Online: needs blinkpy, "
                   "a Blink login and the user's OK to go online. RTSP / ONVIF cameras: camera_snapshot.")
    input_schema = s.BLINK_SNAPSHOT_SCHEMA
    annotations = s.CAPTURE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = str(arguments.get("camera") or "")
        refusal = await _blink_ready(context, f"new snapshot of {name}")
        if refusal:
            return ToolResult.failure(refusal)
        archive = _archive(context)
        label = slug("blink-" + name) or "blink"
        path = archive.media_path(label, "snapshot", "jpg")
        try:
            await _session(context).snapshot(name, path)
        except BlinkError as exc:
            return ToolResult.failure(str(exc))
        item = archive.add(label, "snapshot", [path], source="blink")
        return ToolResult(f"Blink snapshot of {name} saved [id {item.id}].", files=[publish(path, context)])
