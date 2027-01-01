"""The GraphicsBrandKitTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import COLOUR, _DesignTool, _json, _load, _out_folder, _path


class GraphicsBrandKitTool(_DesignTool):
    name = "graphics_brand_kit"
    path_arguments = ("logo", "icc_profile")
    description = (
        "Brand guidelines kit written into a new folder in the chat's outputs: a PDF (A4 landscape pages drawn by "
        "CarlEgid's code: cover, logo variants on light / dark, palette with HEX / RGB / CMYK / CIE Lab and WCAG "
        "contrast on white and black, accessible colour pairs, typography, rules), the palette as ASE, GPL and ACO "
        "files, and from an SVG logo its mono / reverse / greyscale SVG variants. CMYK values go through "
        "icc_profile, or a CMYK profile found on this computer, else the naive formula (marked on the page); spot "
        "colours such as Pantone are not computed. Sources unchanged. Returns the summary (pages, every colour's "
        "values, folder, files). Single colour computations: graphics_colour; recolouring one SVG: graphics_vector.")
    input_schema = {"type": "object", "properties": {
        "name": {"type": "string", "minLength": 1, "description": "The brand name (title of the guidelines)"},
        "tagline": {"type": "string", "description": "Tagline on the cover"},
        "colours": {"type": "array", "minItems": 1, "description": "The brand palette (the PDF shows the first 24)",
                    "items": {"type": "object", "properties": {
                        "name": {"type": "string", "description": "Colour name, e.g. 'Brand red'"},
                        "colour": COLOUR}, "required": ["colour"]}},
        "logo": {"type": "string", "description": "Logo file: SVG (variants made too) or any picture"},
        "fonts": {"type": "array", "description": "Brand fonts (the first 4 are shown)", "items": {
            "type": "object", "properties": {
                "name": {"type": "string", "description": "Font family name"},
                "role": {"type": "string", "description": "Its use, e.g. 'headings'"},
                "path": {"type": "string", "description": "TTF / OTF file for the sample (a substitute font "
                                                          "otherwise, said on the page)"}}}},
        "rules": {"type": "array", "items": {"type": "string"},
                  "description": "Usage rules, one per item (clear space, minimum size, do / don't)"},
        "icc_profile": {"type": "string", "description": "The printer's CMYK .icc profile for the CMYK values"}},
        "required": ["name", "colours"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework.dependencies import current_os
        from engine.domains.arts.graphics import DesignError, brandkit, colour, vectors
        from engine.domains.arts.graphics.images import is_svg, load
        from engine.domains.arts.graphics.printing import find_cmyk_profile
        from engine.formats.graphics.palettes import palette_from_colours, write_palette
        from engine.formats.graphics.svg import svg_bytes

        get = arguments.get
        colours = get("colours") or []
        if not isinstance(colours, list) or not all(isinstance(item, dict) for item in colours):
            raise DesignError("colours: [{\"name\": ..., \"colour\": \"#RRGGBB\"}]")
        folder = _out_folder(context, f"{get('name')}_brand_kit")
        folder.mkdir(parents=True)
        logos = []
        written = []
        logo_path = _path(arguments, context, "logo") if get("logo") else None
        if logo_path is not None:
            image, _note = await _load(logo_path, context, width=1200)
            logos.append(("primary", image))
            if is_svg(logo_path):
                data = svg_bytes(logo_path)
                darkest = min((colour.parse(item.get("colour")) for item in colours), key=colour.relative_luminance)
                for mode, target_colour in (("mono", colour.hex_of(darkest)), ("reverse", "#FFFFFF"),
                                            ("greyscale", None)):
                    text, _counts = vectors.recolour(data, mode, target_colour)
                    variant = folder / f"logo_{mode}.svg"
                    variant.write_text(text, encoding="utf-8")
                    written.append(variant)
                    picture, _ = await load(variant, width=1200)
                    logos.append((mode, picture))
        fonts = []
        for item in get("fonts") or []:
            if isinstance(item, dict):
                entry = dict(item)
                if entry.get("path"):
                    resolved = _path({"path": entry["path"]}, context)
                    entry["path"] = str(resolved) if resolved and resolved.is_file() else ""
                fonts.append(entry)
        profile = _path(arguments, context, "icc_profile") if get("icc_profile") else \
            await asyncio.to_thread(find_cmyk_profile, current_os())
        pages, summary = await asyncio.to_thread(brandkit.build, str(get("name")), colours,
                                                 tagline=str(get("tagline") or ""), logos=logos, fonts=fonts,
                                                 rules=[str(r) for r in get("rules") or []], profile=profile)
        pdf = folder / "brand_guidelines.pdf"
        await asyncio.to_thread(brandkit.save_pdf, pages, pdf, f"{get('name')} brand guidelines")
        written.insert(0, pdf)
        palette = palette_from_colours([item.get("colour") for item in colours], str(get("name")),
                                       [item.get("name") or "" for item in colours])
        for fmt in ("ase", "gpl", "aco"):
            target = folder / f"palette.{fmt}"
            target.write_bytes(write_palette(palette, fmt))
            written.append(target)
        summary.update({"folder": str(folder), "files": [p.name for p in written]})
        return ToolResult(_json(summary), files=written[:8])
