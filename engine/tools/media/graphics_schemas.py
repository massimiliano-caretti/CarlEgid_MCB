"""
Descriptions and input schemas of create_svg and convert_graphic (engine/tools/media/graphics/), and the output
formats convert_graphic knows. Kept apart so that graphics.py holds only the behaviour.

create_svg's drawing follows engine/formats/graphics/svg/write.py build_svg (unknown shape keys are ignored with a note, so
the shape objects never set additionalProperties false); convert_graphic's format aliases (jpg, tif, otf, woff,
png_frames, pages) are the ones run() maps.
"""

from __future__ import annotations

IMAGE_FORMATS = ("png", "jpeg", "webp", "tiff", "jxl")
ANIMATION_FORMATS = ("gif", "apng")
OUTPUT_FORMATS = IMAGE_FORMATS + ANIMATION_FORMATS + ("frames", "layers", "ora", "kra", "psd", "ico", "icns", "gpl",
                                                      "ase", "aco", "pdf", "ttf", "sample")
FORMAT_ALIASES = {"jpg": "jpeg", "tif": "tiff", "otf": "ttf", "woff": "ttf", "png_frames": "frames", "pages": "frames"}

COLOUR = "#rrggbb, a name, rgb(), none or url(#gradient)"
NUMBER = {"type": "number"}

# Only the keys every shape uses are declared (the schema travels in every request offering the tool): the types with
# their geometry and style keys are listed in the type description (build_svg refuses an unknown type naming the
# valid ones, so no enum), and build_svg reads them all (unknown keys ignored with a note)
SHAPE = {"type": "object", "required": ["type"], "properties": {
    "type": {"type": "string",
             "description": "rect x y width height rx; circle cx cy r; ellipse cx cy rx ry; line x1 y1 x2 y2; "
                            "polyline / polygon points [[x, y]]; path d; text x y text font_size anchor; group "
                            "shapes. Also: stroke stroke_width opacity dash rotate transform id"},
    "fill": {"type": "string", "description": COLOUR},
}}

CREATE_SVG_DESCRIPTION = (
    "Creates an SVG drawing and its PNG as new files in the outputs folder. ONE source: drawing (JSON shapes), svg "
    "(SVG text) or path (an .svg / .svgz: only its PNG). The PNG is drawn by headless Chromium (offline) when "
    "installed, else by the built-in rasterizer: say which. Flowcharts / UML: create_diagram; converting graphics "
    "files: convert_graphic."
)

CREATE_SVG_SCHEMA = {
    "type": "object",
    "properties": {
        "drawing": {
            "type": ["object", "string"],
            "description": "{width, height, background, gradients [{id, type linear|radial, stops [[0, "
                           "colour], ...]}], shapes} or its text",
            "properties": {
                "width": {**NUMBER, "description": "px", "default": 800},
                "height": {**NUMBER, "description": "px", "default": 600},
                # build_svg refuses a drawing without shapes ("shapes: a non-empty list"): no required / minItems
                "shapes": {"type": "array", "description": "In order", "items": SHAPE},
            },
        },
        "svg": {"type": "string", "description": "SVG text"},
        "path": {"type": "string", "description": ".svg / .svgz file"},
        "filename": {"type": "string", "description": "Output name"},
        # run() refuses a value outside 0.01-32 with that range (0 / omitted: the drawing's own size)
        "scale": {**NUMBER, "description": "PNG factor 0.01-32 (0: own size)"},
        "background": {"type": "string", "description": "PNG background"},
    },
}

CONVERT_GRAPHIC_DESCRIPTION = (
    "Converts or creates graphics files (new files in the outputs folder). ONE source: path (.svg, .kra, .ora, "
    ".xcf, fonts, palettes, icons, animations, multi-page .tif, Lottie, .ai, .eps, .jxl or an image), paths "
    "(images: layers top first, frames, pages, icon sizes) or colours. format: png/jpeg/webp/tiff/jxl = one picture "
    "(composite, frame N, font sample, swatches); gif/apng = animation; frames/layers = each as PNG; ora/kra = "
    "layered file; psd = an .xcf via GIMP; ico/icns; gpl/ase/aco = palette (from a palette, colours or an image); "
    "pdf = inside an .ai; ttf = a WOFF unpacked; sample = font sheet. .xcf: GIMP when installed; EPS needs "
    "Ghostscript, jxl pillow-jxl-plugin. Say which program made the result. PSD layers, RAW, EXR: convert_photo."
)

CONVERT_GRAPHIC_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "Source file"},
        "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 200,
                  "description": "Images, first = top layer / frame"},
        "colours": {"type": "array", "description": "Palette: #rrggbb, [r, g, b], names or {name, color}",
                    "items": {"type": ["string", "array", "object"], "items": {"type": "number"},
                              "properties": {"name": {"type": "string", "description": "Swatch name"}}}},
        "format": {"type": "string", "enum": list(OUTPUT_FORMATS) + list(FORMAT_ALIASES),
                   "description": "See the description"},
        "filename": {"type": "string", "description": "Output name"},
        "frame": {"type": "integer", "default": 1, "description": "Frame / page / font, from 1"},
        "max_px": {"type": "integer", "minimum": 0, "description": "Longest side px (0: as is; Lottie: 512)"},
        "fps": {**NUMBER, "minimum": 0, "description": "Animation fps (omitted: the source's, or 10)"},
        "loop": {"type": "integer", "minimum": 0, "default": 0, "description": "Repeats, 0 = forever"},
        "sizes": {"type": "array", "items": {"type": "integer"}, "description": "ico sizes px, 1-256"},
        "count": {"type": "integer", "default": 16, "description": "Palette colours from an image, 2-256"},
        "names": {"type": "array", "items": {"type": "string"}, "description": "Layer / colour names"},
        "text": {"type": "string", "description": "Font sample text"},
        "engine": {"type": "string", "default": "auto",
                   "description": ".xcf: gimp, builtin (own composite) or auto (other values: auto)"},
    },
    "required": ["format"],
}
