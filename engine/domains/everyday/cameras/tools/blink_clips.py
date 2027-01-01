"""The BlinkClipsTool tool."""

from __future__ import annotations

from datetime import datetime, timedelta

from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.blink import BlinkError
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _archive,
)

from engine.domains.everyday.cameras.tools.common import _blink_ready, _session


class BlinkClipsTool(DomainTool):
    name = "blink_clips"
    group = GROUP
    description = ("Downloads the Blink motion clips (MP4) saved in the Blink cloud since a date into CarlEgid's "
                   "camera archive, one archive item per new clip (describe them with camera_analyze). Online: needs "
                   "blinkpy, a Blink login and the user's OK to go online.")
    input_schema = s.BLINK_CLIPS_SCHEMA
    annotations = s.CAPTURE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cameras.archive import parse_time

        since = parse_time(str(arguments.get("since") or "")) or (datetime.now().astimezone() - timedelta(days=1))
        camera = str(arguments.get("camera") or "all")
        refusal = await _blink_ready(context, f"download motion clips since {since:%Y-%m-%d %H:%M}")
        if refusal:
            return ToolResult.failure(refusal)
        archive = _archive(context)
        folder = archive.media_path("blink", "clips", "d")
        folder = folder.with_suffix("")
        try:
            clips = await _session(context).download_clips(folder, since.strftime("%Y/%m/%d %H:%M"), camera,
                                                           int(arguments.get("limit") or 10))
        except BlinkError as exc:
            return ToolResult.failure(str(exc))
        ids = [archive.add("blink", "clip", [clip], source="blink", data={"blink_camera": camera}).id for clip in clips]
        return ToolResult(f"{len(clips)} Blink clips archived (ids {', '.join(ids) or 'none'}); analyse them with "
                          "camera_analyze.")
