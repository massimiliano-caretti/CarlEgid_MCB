"""The GraphicsSizesTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.graphics.tools.common import _DesignTool, _json, operation_args

_PROPERTIES = {
    "action": {"type": "string", "enum": ["format", "print_pixels", "effective_ppi", "viewing_ppi", "sign"],
               "default": "format", "description": "What to compute"},
    "name": {"type": "string", "description": "format: a format name (e.g. instagram_story, a4) or search words "
                                              "(e.g. 'banner'); empty lists every format"},
    "width_mm": {"type": "number", "exclusiveMinimum": 0, "description": "Trim / print width in mm"},
    "height_mm": {"type": "number", "exclusiveMinimum": 0, "description": "Trim / print height in mm"},
    "width_px": {"type": "integer", "exclusiveMinimum": 0, "description": "effective_ppi: picture width in px"},
    "height_px": {"type": "integer", "exclusiveMinimum": 0, "description": "effective_ppi: picture height in px"},
    "ppi": {"type": "number", "minimum": 0, "default": 300,
            "description": "print_pixels: resolution, ppi (0 or omitted: 300)"},
    "bleed_mm": {"type": "number", "minimum": 0, "default": 3, "description": "print_pixels: bleed on every side, mm"},
    "distance_m": {"type": "number", "exclusiveMinimum": 0, "description": "Viewing / reading distance in metres"},
    "legibility_index": {"type": "number", "minimum": 0, "default": 30,
                         "description": "sign: feet of reading distance per inch of letter height (0 or omitted: 30)"},
}
_MM = ("width_mm", "height_mm")
_OPERATIONS = {
    "format": OperationSpec("A named social / web / print format (px or mm), or the formats matching search words",
                            operation_args(_PROPERTIES, ("name",))),
    "print_pixels": OperationSpec("Pixels needed for a print size at a ppi, with and without the bleed",
                                  operation_args(_PROPERTIES, (*_MM, "ppi", "bleed_mm"), _MM)),
    "effective_ppi": OperationSpec("Resolution of a picture placed at a print size (the lower axis) and the "
                                   "aspect mismatch", operation_args(_PROPERTIES, ("width_px", "height_px", *_MM),
                                                                     ("width_px", "height_px", *_MM))),
    "viewing_ppi": OperationSpec("The ppi the eye resolves at a viewing distance (1 arcminute acuity)",
                                 operation_args(_PROPERTIES, ("distance_m",), ("distance_m",))),
    "sign": OperationSpec("Minimum letter height for a reading distance (legibility index, US Sign Council)",
                          operation_args(_PROPERTIES, ("distance_m", "legibility_index"), ("distance_m",))),
}


class GraphicsSizesTool(_DesignTool):
    name = "graphics_sizes"
    group = "general"
    path_scope = None
    path_arguments = ()
    read_only = True
    description = (
        "Design sizes and print-resolution arithmetic computed by CarlEgid's code (deterministic). Actions: format "
        "(a named social / web format in px or print format in mm from CarlEgid's table, or search words such as "
        "'instagram story', 'a4', 'banner'; social sizes are the platforms' published recommendations as checked "
        "in 2026 and can change), print_pixels (mm + bleed at a ppi -> px), effective_ppi (a picture's pixels "
        "placed at a print size), viewing_ppi (ppi the eye resolves at a distance, 1 arcminute acuity), sign "
        "(letter height for a reading distance from a legibility index, a guideline). Returns JSON; reads and "
        "writes no file. To check a real file's resolution use graphics_check; to resize pictures to formats use "
        "graphics_resize.")
    input_schema = {"type": "object", "properties": _PROPERTIES}
    operation_key = "action"
    operations = _OPERATIONS
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError, sizes

        action = str(arguments.get("action") or "format")
        number = arguments.get
        if action == "format":
            name = str(number("name") or "")
            try:
                return ToolResult(_json(sizes.lookup(name)))
            except DesignError:
                found = sizes.search(name)
                if not found:
                    raise
                return ToolResult(_json({"matches": found}))
        if action == "print_pixels":
            return ToolResult(_json(sizes.print_pixels(float(number("width_mm") or 0), float(number("height_mm") or 0),
                                                       float(number("ppi") or 300),
                                                       float(3 if number("bleed_mm") is None else number("bleed_mm")))))
        if action == "effective_ppi":
            return ToolResult(_json(sizes.effective_ppi(int(number("width_px") or 0), int(number("height_px") or 0),
                                                        float(number("width_mm") or 0),
                                                        float(number("height_mm") or 0))))
        if action == "viewing_ppi":
            distance = float(number("distance_m") or 0)
            return ToolResult(_json({"distance_m": distance, "ppi": round(sizes.ppi_for_distance(distance), 1),
                                     "method": "1 arcminute visual acuity"}))
        if action == "sign":
            index = float(number("legibility_index") or 30)
            return ToolResult(_json(sizes.letter_height(float(number("distance_m") or 0), index)))
        raise DesignError(f"unknown action {action}")
