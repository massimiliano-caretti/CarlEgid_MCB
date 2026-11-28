"""The WritingContinuityTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.arts.writing import tool_schemas as schemas

from engine.domains.arts.writing.tools.common import _ReadTool, _json, _manuscript


class WritingContinuityTool(_ReadTool):
    name = "writing_continuity"
    description = schemas.CONTINUITY_DESCRIPTION
    input_schema = schemas.CONTINUITY

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.continuity import check

        manuscript = _manuscript(arguments, context)
        report = check(manuscript.chapters, manuscript.characters, bool(arguments.get("day_first", True)))
        report = {"title": manuscript.title, "format": manuscript.format, **report}
        return ToolResult(_json(report))
