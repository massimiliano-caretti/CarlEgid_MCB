"""The WritingStatsTool tool."""

from __future__ import annotations

from datetime import date

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.arts.writing import tool_schemas as schemas

from engine.domains.arts.writing.tools.common import _ReadTool, _json, _manuscript, writing_settings


class WritingStatsTool(_ReadTool):
    name = "writing_stats"
    description = schemas.STATS_DESCRIPTION
    input_schema = schemas.STATS

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.stats import goal, manuscript_stats

        manuscript = _manuscript(arguments, context)
        wpm = int(arguments.get("reading_wpm") or writing_settings(context).reading_wpm)
        result = {"title": manuscript.title, "format": manuscript.format,
                  **manuscript_stats(manuscript.chapters, wpm)}
        if arguments.get("target_words"):
            deadline = date.fromisoformat(str(arguments["deadline"])) if arguments.get("deadline") else None
            result["goal"] = goal(result["total"]["words"], int(arguments["target_words"]), deadline)
        return ToolResult(_json(result))
