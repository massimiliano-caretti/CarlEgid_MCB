"""The GraphicsPrintTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.graphics.tools.common import (
    COLOUR, OUTPUTS_NOTE, _DesignTool, _json, _load, _out_folder, _outputs, _path, _program, operation_args,
)

_PROPERTIES = {
    "action": {"type": "string", "enum": ["print_ready", "separations"], "description": "What to produce"},
    "path": {"type": "string", "description": "The artwork (any picture or SVG)"},
    "width_mm": {"type": "number", "exclusiveMinimum": 0, "description": "print_ready: trim width, mm"},
    "height_mm": {"type": "number", "exclusiveMinimum": 0, "description": "print_ready: trim height, mm"},
    "bleed_mm": {"type": "number", "minimum": 0, "default": 3, "description": "print_ready: bleed on every side, mm"},
    "ppi": {"type": "number", "maximum": 2400, "default": 300,
            "description": "print_ready: resolution, 50-2400 (0 or omitted: 300; 1-49 refused by the tool)"},
    "bleed_mode": {"type": "string", "enum": ["cover", "mirror", "none"], "default": "cover",
                   "description": "print_ready: cover = artwork scaled over trim + bleed; mirror = edges mirrored "
                                  "into the bleed; none = the artwork already includes the bleed"},
    "crop_marks": {"type": "boolean", "default": True, "description": "print_ready: crop marks outside the bleed"},
    "icc_profile": {"type": "string", "description": "print_ready: the printer's CMYK .icc profile (when omitted: "
                                                     "a CMYK profile found on this computer, else the naive formula)"},
    "intent": {"type": "string", "enum": ["perceptual", "relative", "saturation", "absolute"], "default": "relative",
               "description": "print_ready: ICC rendering intent"},
    "pdfx": {"type": "boolean", "default": False,
             "description": "print_ready: also write a PDF/X-3 through Ghostscript (needs a CMYK profile)"},
    "inks": {"type": "array", "items": COLOUR, "description": "separations: the ink colours (the picture's dominant "
                                                             "colours when omitted)"},
    "count": {"type": "integer", "default": 4,
              "description": "separations: how many dominant colours to use when inks is omitted (clamped to 1-12; 0 or omitted: 4)"},
    "substrate": {**COLOUR, "description": "separations: the garment / paper colour, left without ink"},
}


class GraphicsPrintTool(_DesignTool):
    name = "graphics_print"
    description = (
        "Print production files computed by CarlEgid's code. print_ready: the artwork at width_mm x height_mm plus "
        "bleed_mm at ppi, with crop marks, converted to CMYK through icc_profile or a CMYK profile found on this "
        "computer (Little CMS; else the naive formula, said in the result), saved as a CMYK TIFF and a PDF with "
        "TrimBox / BleedBox; pdfx=true adds a PDF/X-3 made by Ghostscript when installed (availability: see doctor / "
        "capability discovery) and checks it. separations: screen-printing films, one solid positive PNG per ink "
        "(inks given or the count dominant colours, each pixel to the nearest ink in CIE Lab; no halftoning), with "
        "each ink's coverage; substrate = garment colour left bare. " + OUTPUTS_NOTE + " Returns the geometry / "
        "colour notes or the ink report and file names. To check an existing file use graphics_check; pixel "
        "arithmetic only: graphics_sizes.")
    input_schema = {"type": "object", "properties": _PROPERTIES, "required": ["action", "path"]}
    operation_key = "action"
    operations = {
        "print_ready": OperationSpec(
            "CMYK TIFF + PDF at the trim size with bleed and crop marks (optional PDF/X-3)",
            operation_args(_PROPERTIES, ("path", "width_mm", "height_mm", "bleed_mm", "ppi", "bleed_mode",
                                         "crop_marks", "icc_profile", "intent", "pdfx"),
                           ("path", "width_mm", "height_mm"))),
        "separations": OperationSpec("Screen-printing films, one per ink, with coverage",
                                     operation_args(_PROPERTIES, ("path", "inks", "count", "substrate"))),
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)
    path_arguments = ("path", "icc_profile")

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework.dependencies import current_os
        from engine.domains.arts.graphics import DesignError, printing

        path = _path(arguments, context)
        image, note = await _load(path, context)
        get = arguments.get
        if get("action") == "separations":
            films, report = await asyncio.to_thread(printing.separations, image, get("inks"), int(get("count") or 4),
                                                    get("substrate"))
            folder = _out_folder(context, f"{path.stem}_separations")
            folder.mkdir(parents=True)
            written = []
            for index, (ink, film) in enumerate(films, start=1):
                target = folder / f"{index:02d}_{ink.lstrip('#')}.png"
                film.save(target, "PNG", dpi=(300, 300))
                written.append(target)
            report.update({"source": note, "folder": str(folder), "films": [p.name for p in written]})
            return ToolResult(_json(report), files=written[:8])
        if not get("width_mm") or not get("height_mm"):
            raise DesignError("print_ready needs width_mm and height_mm (the trim size)")
        ppi = float(get("ppi") or 300)
        page, geometry = await asyncio.to_thread(printing.compose, image, (float(get("width_mm")),
                                                                            float(get("height_mm"))),
                                                 float(3 if get("bleed_mm") is None else get("bleed_mm")), ppi,
                                                 str(get("bleed_mode") or "cover"), bool(get("crop_marks", True)))
        profile = _path(arguments, context, "icc_profile") if get("icc_profile") else \
            await asyncio.to_thread(printing.find_cmyk_profile, current_os())
        if profile is not None and not profile.is_file():
            raise DesignError(f"ICC profile not found: {profile}")
        cmyk, colour_note = await asyncio.to_thread(printing.to_cmyk, page, profile, str(get("intent") or "relative"))
        tiff = _outputs(context, f"{path.stem}_print", ".tif")
        await asyncio.to_thread(cmyk.save, tiff, "TIFF", compression="tiff_lzw", dpi=(ppi, ppi))
        pdf = _outputs(context, f"{path.stem}_print", ".pdf")
        await asyncio.to_thread(printing.write_pdf, cmyk, pdf, geometry, path.stem)
        written = [tiff, pdf]
        report = {"source": note, "geometry": geometry, "colour": colour_note, "tiff": tiff.name, "pdf": pdf.name}
        if get("pdfx"):
            program, _key, problem = _program(context, "ghostscript")
            if problem:
                report["pdfx"] = problem
            elif profile is None:
                report["pdfx"] = "PDF/X needs a CMYK ICC profile (none given or found)"
            else:
                target = _outputs(context, f"{path.stem}_print_PDFX", ".pdf")
                try:
                    await asyncio.to_thread(printing.pdfx, pdf, target, profile, program, geometry, path.stem)
                    from engine.domains.arts.graphics.checks import pdf_preflight

                    checked = await asyncio.to_thread(pdf_preflight, target, geometry["bleed_mm"])
                    report["pdfx"] = {"file": target.name, "version": checked.get("pdfx_version"),
                                      "output_intents": checked.get("output_intents"), "issues": checked.get("issues")}
                    written.append(target)
                except DesignError as exc:
                    report["pdfx"] = str(exc)
        return ToolResult(_json(report), files=written)
