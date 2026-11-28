"""The GraphicsCheckTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import COLOUR, _DesignTool, _errors, _json, _load, _path
from engine.core.service_views import SettingsView


class GraphicsCheckTool(_DesignTool):
    name = "graphics_check"
    read_only = True
    description = (
        "Checks one design file and reports what it measured (JSON); the file is only read. By type: a raster "
        "picture gets a print preflight (pixels, colour mode, embedded ICC profile, stored ppi, transparency; with "
        "width_mm and height_mm also the effective ppi with the bleed against the ppi wanted, and the aspect "
        "mismatch); a PDF its encryption, page boxes (TrimBox / BleedBox, bleed per side), PDF/X version and output "
        "intent, fonts embedded or not; an SVG its size, viewBox, fonts, text left as text, embedded pictures, "
        "external references and colours used; a font "
        "file (TTF / OTF...) the licence and embedding permission stored in the font. With brand_colours: every "
        "colour used (SVG paints, a picture's dominant colours) matched to the nearest brand colour by CIEDE2000 "
        "within tolerance (neutral greys pass; PDF colours are not extracted), plus brand_fonts against the fonts "
        "found. To make a print-ready file use graphics_print; size arithmetic without a file: graphics_sizes.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The file to check: picture, PDF, SVG or font file"},
        "width_mm": {"type": "number", "minimum": 0,
                     "description": "Pictures: trim width in mm (with height_mm enables the print checks; 0 or omitted: none)"},
        "height_mm": {"type": "number", "minimum": 0, "description": "Pictures: trim height in mm"},
        "bleed_mm": {"type": "number", "minimum": 0,
                     "description": "Bleed per side in mm; when omitted: 3 for a PDF, 0 for a picture"},
        "ppi_wanted": {"type": "number", "minimum": 0,
                       "description": "Pictures: resolution wanted in ppi; 0 or omitted: from viewing_distance_m, "
                                      "else 300"},
        "viewing_distance_m": {"type": "number", "minimum": 0,
                               "description": "Pictures: viewing distance in metres (sets the ppi wanted from "
                                              "1 arcminute acuity)"},
        "brand_colours": {"type": "array", "items": COLOUR, "description": "The brand palette to check against"},
        "brand_fonts": {"type": "array", "items": {"type": "string"},
                        "description": "Font family names allowed by the brand (SVG with brand_colours, or PDF)"},
        "tolerance": {"type": "number", "minimum": 0, "default": 3,
                      "description": "Brand colour tolerance as CIEDE2000 delta E (0 or omitted: 3)"}}, "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError, checks
        from engine.formats.graphics import FONT_SUFFIXES

        path = _path(arguments, context)
        if path is None or not path.is_file():
            raise DesignError(f"file not found: {path}")
        suffix = path.suffix.lower()
        get = arguments.get
        if suffix in FONT_SUFFIXES:
            services: SettingsView = context.services
            python = getattr(services.settings.agent, "python_executable", None)
            return ToolResult(_json({"fonts": await asyncio.to_thread(checks.font_licence, path, python)}))
        brand = get("brand_colours")
        tolerance = float(get("tolerance") or 3.0)
        if suffix == ".pdf":
            bleed = float(3 if get("bleed_mm") is None else get("bleed_mm"))
            report = await asyncio.to_thread(checks.pdf_preflight, path, bleed)
            if brand or get("brand_fonts"):
                fonts = [item["name"] for item in report.get("fonts", [])]
                report["brand"] = checks.brand_check({}, brand or ["#000000"], tolerance, fonts, get("brand_fonts"))
                report["brand"]["note"] = "PDF colours are not extracted: render a page and check the picture"
            return ToolResult(_json(report))
        if suffix in (".svg", ".svgz"):
            report = await asyncio.to_thread(checks.svg_preflight, path)
            if brand:
                report["brand"] = checks.brand_check(report["colours"], brand, tolerance, report["fonts"],
                                                     get("brand_fonts"))
            return ToolResult(_json(report))
        report = {}
        try:
            report = await asyncio.to_thread(
                checks.raster_preflight, path, get("width_mm"), get("height_mm"), float(get("bleed_mm") or 0),
                get("ppi_wanted"), get("viewing_distance_m"))
        except _errors():
            report = {"file": path.name, "note": "not a raster file Pillow opens directly: preview used"}
        if brand:
            image, note = await _load(path, context)
            report["brand"] = checks.brand_check(checks.raster_colours(image), brand, tolerance)
            report["brand"]["source"] = note
        return ToolResult(_json(report))
