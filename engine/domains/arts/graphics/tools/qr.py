"""The GraphicsQrTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import (
    COLOUR, OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _path, _program, _require,
)


class GraphicsQrTool(_DesignTool):
    name = "graphics_qr"
    path_arguments = ("logo",)
    description = (
        "QR code with brand colours made by segno (needs the segno library; availability: see doctor / capability "
        "discovery): a PNG, plus an SVG when there is no logo, and its scannability checks computed by CarlEgid's "
        "code: contrast and inversion of dark / light, quiet zone, logo share against the error-correction level, "
        "module size and a rule-of-thumb scanning distance at print_width_mm. The PNG is decoded back by zbarimg "
        "when installed (else the result says it was not decoded). " + OUTPUTS_NOTE + " Returns the version, "
        "checks, issues and file names.")
    input_schema = {"type": "object", "properties": {
        "content": {"type": "string", "minLength": 1, "description": "The text / URL to encode"},
        "dark": {**COLOUR, "default": "#000000", "description": "Colour of the dark modules"},
        "light": {**COLOUR, "default": "#FFFFFF", "description": "Colour of the light modules and quiet zone"},
        "error": {"type": "string", "enum": ["L", "M", "Q", "H"],
                  "description": "Error-correction level (recovers about 7 / 15 / 25 / 30%); when omitted: H with "
                                 "a logo, else M"},
        "border": {"type": "integer", "minimum": 0, "default": 4, "description": "Quiet zone, in modules"},
        "logo": {"type": "string", "description": "Logo picture pasted in the centre on a light pad"},
        "logo_percent": {"type": "number", "minimum": 0, "maximum": 100, "default": 10,
                         "description": "With logo: its area as a percent of the code (0 or omitted: 10)"},
        "print_width_mm": {"type": "number", "minimum": 0,
                           "description": "Printed width of the code in mm (module size check; 0 or omitted: none)"},
        "scale": {"type": "integer", "minimum": 0, "default": 20,
                  "description": "PNG pixels per module (0 or omitted: 20)"}},
        "required": ["content"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import qr

        problem = _require(context, ["segno"])
        if problem:
            return ToolResult.failure(problem)
        get = arguments.get
        logo = None
        share = 0.0
        if get("logo"):
            logo, _ = await _load(_path(arguments, context, "logo"), context)
            share = float(get("logo_percent") or 10) / 100
        error = str(get("error") or ("H" if logo else "M"))
        code = qr.make(str(get("content") or ""), error)
        dark, light = get("dark") or "#000000", get("light") or "#FFFFFF"
        border = int(4 if get("border") is None else get("border"))
        report = qr.check(code, dark, light, border, share, get("print_width_mm"))
        image, svg = await asyncio.to_thread(qr.render, code, dark, light, border, int(get("scale") or 20), logo, share)
        png = _outputs(context, "qr_code", ".png")
        image.save(png, "PNG")
        written = [png]
        if svg:
            target = png.with_suffix(".svg")
            if not target.exists():
                target.write_text(svg, encoding="utf-8")
                written.append(target)
        program, _key, missing = _program(context, "zbarimg")
        if program:
            from engine.domains.arts.graphics.programs import zbar_decode

            decoded = await asyncio.to_thread(zbar_decode, program, png)
            report["decoded_by_zbarimg"] = decoded
            report["decodes_correctly"] = str(get("content")) in decoded
            if not report["decodes_correctly"]:
                report["issues"].append("zbarimg could not read the content back: the code will not scan reliably")
        else:
            report["decoded_by_zbarimg"] = "not checked (zbarimg not installed): " + missing.splitlines()[0]
        report["files"] = [p.name for p in written]
        return ToolResult(_json(report), files=written)
