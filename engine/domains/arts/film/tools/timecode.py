"""The FilmTimecodeTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.arts.film.tools.common import _FilmTool, _json
from engine.domains.arts.film.tools.schemas_read import (
    READ_ANNOTATIONS, TIMECODE_DESCRIPTION, TIMECODE_OPERATIONS, TIMECODE_SCHEMA,
)


# --------------------------------------------------------------------------- #
# Timecode (main loop too)
# --------------------------------------------------------------------------- #

class FilmTimecodeTool(_FilmTool):
    name = "film_timecode"
    group = "general"
    read_only = True
    path_scope = None
    description = TIMECODE_DESCRIPTION
    input_schema = TIMECODE_SCHEMA
    operations = TIMECODE_OPERATIONS
    operation_key = "action"
    annotations = READ_ANNOTATIONS

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film.timecode import compute

        values = arguments.get("values")
        values = [values] if isinstance(values, (str, int, float)) else list(values or [])
        return ToolResult(_json(compute(str(arguments.get("action") or "convert"), arguments.get("fps") or "25",
                                        values, bool(arguments.get("drop_frame")), arguments.get("to_fps"))))
