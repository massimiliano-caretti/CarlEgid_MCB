"""
Tools of the "graphics" domain agent (engine/domains/arts/graphics/agent.py): graphic design and motion graphics.
Every size, colour, contrast, check and conversion is computed by engine/domains/arts/graphics (or by a free program run headless),
never written by the model.

  graphics_colour      colour values, WCAG contrast, palette contrast matrix, harmonies, tints / shades, colour-blind
                       confusions, nearest brand colour (also a keyword-only main-loop tool)
  graphics_sizes       exact social / web / print formats, print pixels with bleed, effective ppi, ppi for a viewing
                       distance, sign letter height (also a keyword-only main-loop tool)
  graphics_check       print preflight (raster / PDF / SVG), brand consistency, font licence
  graphics_resize      one design to many sizes (cover / contain / pad, focal point)
  graphics_batch       an SVG template with {{fields}} filled from a CSV: one design per row (+ PNG)
  graphics_icons       favicon / Android / iOS / macOS / Windows icon sets
  graphics_print       print-ready TIFF + PDF (bleed, crop marks, CMYK by ICC, PDF/X by Ghostscript), screen-printing
                       separations
  graphics_cutfile     plotter / die-cut paths: SVG, DXF, HPGL
  graphics_vector      raster -> SVG (vtracer / potrace), SVG optimisation, recolouring (mono / reverse / greyscale /
                       map)
  graphics_mockup      a design placed in perspective on a photo
  graphics_qr          QR codes with brand colours, scannability checked (decoded back by zbarimg when installed)
  graphics_animate     animated logos and kinetic typography: GIF / APNG / WebP / MP4 / WebM / Lottie / CSS SVG
  graphics_background  background removal (rembg, offline) and e-commerce white backgrounds
  graphics_simulate    the design as seen with protanopia / deuteranopia / tritanopia / achromatopsia
  graphics_brand_kit   brand guidelines PDF + palette files (ASE / GPL / ACO) + logo variants
  graphics_export      Inkscape, Synfig, Blender, FontForge and font subsetting run headless

Sources are never changed; every file written goes to the chat's outputs folder with a name that replaces nothing.
"""

from __future__ import annotations

# Split by responsibility into: common, animate, background, batch, brand_kit, check, colour, cutfile, export,
# icons, mockup, print, qr, resize, simulate, sizes, vector, catalog. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "truncate"),
    "engine.domains.arts.graphics.tools.common": (
        "MAX_RESULT_CHARS", "MAX_SOURCES", "_DesignTool", "_agent", "_errors", "_json", "_load", "_out_folder",
        "_outputs", "_path", "_paths", "_program", "_require", "_writing_tools",
    ),
    "engine.domains.arts.graphics.tools.animate": ("GraphicsAnimateTool",),
    "engine.domains.arts.graphics.tools.background": ("GraphicsBackgroundTool",),
    "engine.domains.arts.graphics.tools.batch": ("GraphicsBatchTool",),
    "engine.domains.arts.graphics.tools.brand_kit": ("GraphicsBrandKitTool",),
    "engine.domains.arts.graphics.tools.check": ("GraphicsCheckTool",),
    "engine.domains.arts.graphics.tools.colour": ("GraphicsColourTool", "_colours"),
    "engine.domains.arts.graphics.tools.cutfile": ("GraphicsCutfileTool",),
    "engine.domains.arts.graphics.tools.export": ("GraphicsExportTool",),
    "engine.domains.arts.graphics.tools.icons": ("GraphicsIconsTool",),
    "engine.domains.arts.graphics.tools.mockup": ("GraphicsMockupTool",),
    "engine.domains.arts.graphics.tools.print": ("GraphicsPrintTool",),
    "engine.domains.arts.graphics.tools.qr": ("GraphicsQrTool",),
    "engine.domains.arts.graphics.tools.resize": ("GraphicsResizeTool", "MAX_SIZES", "_size_list"),
    "engine.domains.arts.graphics.tools.simulate": ("GraphicsSimulateTool",),
    "engine.domains.arts.graphics.tools.sizes": ("GraphicsSizesTool",),
    "engine.domains.arts.graphics.tools.vector": ("GraphicsVectorTool",),
    "engine.domains.arts.graphics.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json"))
