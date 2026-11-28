"""The WritingReadabilityTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.arts.writing import tool_schemas as schemas

from engine.domains.arts.writing.tools.common import _ReadTool, _json, _manuscript


class WritingReadabilityTool(_ReadTool):
    name = "writing_readability"
    description = schemas.READABILITY_DESCRIPTION
    input_schema = schemas.READABILITY

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.readability import analyse

        manuscript = _manuscript(arguments, context)
        language = str(arguments.get("language") or "")
        result = {"title": manuscript.title, "total": analyse(manuscript.text, language).to_dict()}
        if arguments.get("per_chapter", True) and len(manuscript.chapters) > 1:
            chapters = []
            for chapter in manuscript.chapters:
                try:
                    chapters.append({"chapter": chapter.title, **analyse(chapter.text, language).to_dict()})
                except ValueError:
                    continue
            result["chapters"] = chapters
        return ToolResult(_json(result))
