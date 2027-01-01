"""The WritingManuscriptTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.arts.writing import tool_schemas as schemas

from engine.domains.arts.writing.tools.common import MAX_RESULT_CHARS, _ReadTool, _json, _manuscript


class WritingManuscriptTool(_ReadTool):
    name = "writing_manuscript"
    description = schemas.MANUSCRIPT_DESCRIPTION
    input_schema = schemas.MANUSCRIPT

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.text import words

        manuscript = _manuscript({"path": arguments.get("path")}, context)
        if arguments.get("chapter"):
            index = int(arguments["chapter"]) - 1
            if not 0 <= index < len(manuscript.chapters):
                return ToolResult.failure(f"chapter must be 1..{len(manuscript.chapters)}")
            chapter = manuscript.chapters[index]
            return ToolResult(truncate(f"# {chapter.title}\n\n{chapter.text}", MAX_RESULT_CHARS))
        outline = [{"number": i + 1, "title": c.title, "words": len(words(c.text))}
                   for i, c in enumerate(manuscript.chapters)]
        return ToolResult(_json({"title": manuscript.title, "format": manuscript.format, "chapters": outline,
                                 "total_words": sum(item["words"] for item in outline),
                                 "characters": manuscript.characters, "notes": manuscript.notes}))
