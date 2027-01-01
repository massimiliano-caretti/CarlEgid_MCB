"""The WritingMetreTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.arts.writing import tool_schemas as schemas

from engine.domains.arts.writing.tools.common import _ReadTool, _json, _path


class WritingMetreTool(_ReadTool):
    name = "writing_metre"
    description = schemas.METRE_DESCRIPTION
    input_schema = schemas.METRE

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError
        from engine.domains.arts.writing.metre import scan

        path = _path(arguments, context)
        text = path.read_text(encoding="utf-8", errors="replace")[:500_000] if path else str(arguments.get("text") or "")
        try:
            return ToolResult(_json(scan(text, str(arguments.get("language") or ""))))
        except MusicError as exc:
            raise ValueError(str(exc)) from exc
