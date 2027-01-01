"""The FilmScreenplayTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult, truncate

from engine.domains.arts.film.tools.common import MAX_RESULT_CHARS, _FilmTool, _json, _script
from engine.domains.arts.film.tools.schemas_read import (
    READ_ANNOTATIONS, SCREENPLAY_DESCRIPTION, SCREENPLAY_OPERATIONS, SCREENPLAY_SCHEMA,
)


class FilmScreenplayTool(_FilmTool):
    name = "film_screenplay"
    read_only = True
    description = SCREENPLAY_DESCRIPTION
    input_schema = SCREENPLAY_SCHEMA
    operations = SCREENPLAY_OPERATIONS
    operation_key = "action"
    annotations = READ_ANNOTATIONS

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError, production, screenplay

        script = _script(arguments, context)
        action = str(arguments.get("action") or "outline")
        if action == "outline":
            return ToolResult(_json({"title": script.title, "scenes": screenplay.outline(script)}))
        if action == "stats":
            return ToolResult(_json(screenplay.stats(script)))
        if action == "breakdown":
            return ToolResult(_json(production.breakdown(script)))
        if action == "dialogue":
            return ToolResult(_json(screenplay.dialogue_lines(script)))
        if action == "scene":
            wanted = str(arguments.get("scene") or "").strip()
            scene = next((s for s in script.scenes if s.number == wanted or str(s.index) == wanted), None)
            if scene is None:
                raise FilmError(f"scene {wanted} not found ({len(script.scenes)} scenes)")
            single = screenplay.Screenplay(elements=scene.elements)
            return ToolResult(truncate(screenplay.write_fountain(single), MAX_RESULT_CHARS))
        raise FilmError("action must be outline, stats, breakdown, dialogue or scene")
