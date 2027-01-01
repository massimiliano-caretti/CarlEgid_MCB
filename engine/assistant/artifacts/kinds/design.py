"""
The design kind: a free canvas of shapes, text and pictures that the user edits in the page (assets/design.js:
select one or several, drag, resize, edit text, add, delete, colour, arrange, undo / redo; design_view.js: zoom and
pan; design_inspect.js: the Inspect panel with every value, its CSS, align / distribute, group / ungroup;
assets/design_tokens.js: the design's tokens) and saves as a new version.

  design.json   {"width": 1200, "height": 800, "background": colour,
                 "role": "system" (optional: this design is a design system others import),
                 "system": "<artifact id>" (optional: import that design system's tokens),
                 "tokens": {"colors": {...}, "fonts": {...}, "spacing": {...}, "radii": {...}, "sizes": {...}},
                 "shapes": [{"id", "type": rect | ellipse | line | text | image, "x", "y", "w", "h", "fill", "stroke",
                             "stroke_width", "radius", "text", "size", "color", "weight", "font",
                             "opacity" (0-1, kept when below 1), "group" (shapes with the same group move and align
                             together), "src" (image: an asset of the AppliCE or a data: picture, image_refs.py)}]}
                a shape's value may name a token: "fill": "{colors.primary}", "radius": "{radii.md}", "font":
                "{fonts.heading}", "size": "{sizes.title}", "x": "{spacing.lg}" (design_tokens.py)
  tokens        the imported system's (the snapshot _system/tokens.json the core writes at publish, design_systems.py
                checks that the system is the same owner's or shared with him) with the design's own on top
  render        {"index.html": the canvas (a static SVG, readable and printable without script, which the editor
                 replaces; a design system also shows its token sheet), design.json kept}
  saving        window.carlegid.publish({files: {"design.json": text}, label}) through assets/office.js (the unsaved
                dot, Ctrl+S, the newer-version notice); outside CarlEgid the page downloads the JSON
  EXPORTS       json (the design, references kept), svg (the drawing), html (the page), png (CarlEgid's rasterizer),
                pdf (the drawing printed at its size through pdf.py), zip (the design's files: design.json, design.svg,
                index.html, tokens.json when it has tokens); the svg, png, pdf, html and zip carry the pictures inside
Colours, fonts and numbers are checked here (normalize) so neither the static SVG nor the editor sees anything else.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import design_tokens, image_refs, kind_code
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, json_problems,
                                                   kept_sources, size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.design_sheet import HINT, LABELS, inspect_panel, token_sheet, toolbar
from engine.assistant.artifacts.kinds.pdf import PDF_MEDIA_TYPE, html_to_pdf, missing_pdf_tool
from engine.assistant.artifacts.kinds.theme import json_island, page

ENTRY = "design.json"
SHAPE_TYPES = ("rect", "ellipse", "line", "text", "image")
MAX_SHAPES = 2000
MAX_SIDE = 10000
MAX_TEXT = 5000
DEFAULTS = {"width": 1200, "height": 800, "background": "#ffffff"}
_COLOUR = re.compile(r"^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,20}|rgba?\([\d\s.,%]+\)|var\(--[a-z0-9-]{1,20}\))$")
_FONT = re.compile(r"^[A-Za-z0-9 ,\"'_-]{1,120}$")


def colour(value, fallback: str) -> str:
    text = str(value).strip() if isinstance(value, str) else ""
    return text if _COLOUR.match(text) else fallback


def _number(value, fallback: float, low: float = -MAX_SIDE, high: float = MAX_SIDE) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if number != number:                      # NaN
        return fallback
    return round(min(max(number, low), high), 2)


def _font(value) -> str:
    text = str(value).strip() if isinstance(value, str) else ""
    return text if _FONT.match(text) else ""


class _Reader:
    """A shape's values with its token references resolved (and remembered in "refs", so a save keeps them)."""

    def __init__(self, shape: dict, tokens: dict):
        self.shape, self.tokens, self.refs = shape, tokens, {}

    def get(self, field: str, kind: str):
        value = self.shape.get(field)
        if design_tokens.reference(value):
            resolved = design_tokens.resolve(value, self.tokens, kind)
            if resolved is not None:
                self.refs[field] = str(value).strip()
            return resolved
        return value


def normalize_shape(shape: dict, index: int, tokens: dict | None = None) -> dict | None:
    kind = shape.get("type")
    if kind not in SHAPE_TYPES:
        return None
    read = _Reader(shape, tokens or {})
    line = kind == "line"
    clean = {"id": re.sub(r"[^\w-]", "", str(shape.get("id") or ""))[:40] or f"s{index + 1}", "type": kind,
             "x": _number(read.get("x", "number"), 0), "y": _number(read.get("y", "number"), 0),
             "w": _number(read.get("w", "number"), 160, -MAX_SIDE if line else 1),
             "h": _number(read.get("h", "number"), 40 if kind == "text" else 100, -MAX_SIDE if line else 1),
             "stroke": colour(read.get("stroke", "colour"), "#333333" if line else "none"),
             "stroke_width": _number(read.get("stroke_width", "number"), 2, 0, 100)}
    if kind in ("rect", "ellipse"):
        clean["fill"] = colour(read.get("fill", "colour"), "#2a78d6" if kind == "rect" else "#1baf7a")
        clean["radius"] = _number(read.get("radius", "number"), 0, 0, 1000) if kind == "rect" else 0
    if kind == "image":
        clean["src"] = image_refs.clean_src(shape.get("src"))
        if not clean["src"]:
            return None
    opacity = _number(shape.get("opacity"), 1, 0, 1)
    if opacity < 1:
        clean["opacity"] = opacity
    group = re.sub(r"[^\w-]", "", str(shape.get("group") or ""))[:40]
    if group:
        clean["group"] = group
    if kind == "text":
        clean["text"] = str(shape.get("text") or "")[:MAX_TEXT]
        clean["size"] = _number(read.get("size", "number"), 24, 4, 400)
        clean["color"] = colour(read.get("color", "colour"), "#0b0b0b")
        clean["weight"] = "bold" if shape.get("weight") == "bold" else "normal"
        clean["font"] = _font(read.get("font", "font"))
    if read.refs:
        clean["refs"] = read.refs
    return clean


def _raw(source: Source) -> dict:
    try:
        value = json.loads(text_of(source, ENTRY) or "{}")
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def load(source: Source) -> dict:
    """The design with every field checked (an unreadable file gives an empty canvas); "tokens" are the design's
    own, "imported" the system's, the shapes drawn with both (the design's own win)."""
    value = _raw(source)
    own = design_tokens.clean(value.get("tokens"))
    imported = design_tokens.imported(source, "design")
    tokens = design_tokens.merge(imported, own)
    shapes = value.get("shapes") if isinstance(value.get("shapes"), list) else []
    clean = [normalize_shape(shape, index, tokens) for index, shape in enumerate(shapes[:MAX_SHAPES])
             if isinstance(shape, dict)]
    background = value.get("background")
    resolved = design_tokens.resolve(background, tokens, "colour")
    design = {"width": _number(value.get("width"), DEFAULTS["width"], 50, MAX_SIDE),
              "height": _number(value.get("height"), DEFAULTS["height"], 50, MAX_SIDE),
              "background": colour(resolved if resolved is not None else background, DEFAULTS["background"]),
              "shapes": [shape for shape in clean if shape]}
    if resolved is not None:
        design["background_ref"] = str(background).strip()
    if value.get("role") == "system":
        design["role"] = "system"
    system = design_tokens.wanted_system("design", source)
    if system:
        design["system"] = system
        design["system_title"] = design_tokens.snapshot(source).get("title", "") if imported else ""
    if own:
        design["tokens"] = own
    if imported:
        design["imported"] = imported
    return design


def saved(design: dict) -> dict:
    """The design as design.json keeps it: references written back in place of their values."""
    out = {key: design[key] for key in ("width", "height", "background", "role", "system", "tokens") if key in design}
    if design.get("background_ref"):
        out["background"] = design["background_ref"]
    shapes = []
    for shape in design["shapes"]:
        item = {key: value for key, value in shape.items() if key != "refs" and value not in ("", None)}
        item.update(shape.get("refs", {}))
        shapes.append(item)
    out["shapes"] = shapes
    return out


def _a(value) -> str:
    return escape(str(value), quote=True)


def shape_svg(shape: dict, source: Source | None = None) -> str:
    """One shape as SVG; with `source` (an export) a picture is carried inside as a data: address."""
    seen = f' opacity="{shape["opacity"]}"' if "opacity" in shape else ""
    common = (f'data-id="{_a(shape["id"])}" stroke="{_a(shape["stroke"])}" stroke-width="{shape["stroke_width"]}"'
              + seen)
    x, y, w, h = shape["x"], shape["y"], shape["w"], shape["h"]
    if shape["type"] == "image":
        src = image_refs.inline(shape["src"], source) if source is not None else shape["src"]
        if not src:                                    # its bytes are not there: an empty frame keeps its place
            return f'<rect data-id="{_a(shape["id"])}" x="{x}" y="{y}" width="{w}" height="{h}" fill="#f1f1f1"/>'
        return (f'<image data-id="{_a(shape["id"])}" href="{_a(src)}" x="{x}" y="{y}" width="{w}" height="{h}" '
                f'preserveAspectRatio="none"{seen}/>')
    if shape["type"] == "rect":
        return (f'<rect {common} x="{x}" y="{y}" width="{w}" height="{h}" rx="{shape["radius"]}" '
                f'fill="{_a(shape["fill"])}"/>')
    if shape["type"] == "ellipse":
        return (f'<ellipse {common} cx="{x + w / 2}" cy="{y + h / 2}" rx="{w / 2}" ry="{h / 2}" '
                f'fill="{_a(shape["fill"])}"/>')
    if shape["type"] == "line":
        return f'<line {common} x1="{x}" y1="{y}" x2="{x + w}" y2="{y + h}" stroke-linecap="round"/>'
    lines = shape["text"].split("\n") or [""]
    spans = "".join(f'<tspan x="{x}" dy="{0 if i == 0 else 1.2}em">{escape(line)}</tspan>'
                    for i, line in enumerate(lines))
    font = f' font-family="{_a(shape["font"])}"' if shape.get("font") else ""
    return (f'<text data-id="{_a(shape["id"])}" x="{x}" y="{y + shape["size"]}" font-size="{shape["size"]}" '
            f'font-weight="{shape["weight"]}"{font} fill="{_a(shape["color"])}"{seen}>{spans}</text>')


# the page's own font stack (theme.py's body), written on the drawing so an export (svg, png, pdf) is drawn in it
# too and not in a viewer's default serif
FONT_STACK = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Noto Sans', 'DejaVu Sans', Arial, sans-serif"


def design_svg(design: dict, standalone: bool = False, source: Source | None = None) -> str:
    """The canvas as SVG; with `source` (an export) its pictures carried inside."""
    width, height = design["width"], design["height"]
    shapes = "".join(shape_svg(shape, source) for shape in design["shapes"])
    size = f' width="{width}" height="{height}"' if standalone else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" class="canvas-svg" viewBox="0 0 {width} {height}"{size} '
            f'font-family="{FONT_STACK}" role="img" aria-label="Design canvas"><rect class="canvas-bg" width="{width}" height="{height}" '
            f'fill="{_a(design["background"])}"/>{shapes}</svg>')


def _carried(design: dict, source: Source) -> dict:
    """The design with its pictures carried inside (a downloaded page has no asset store to load them from)."""
    shapes = [{**shape, "src": image_refs.inline(shape["src"], source) or shape["src"]} if shape["type"] == "image"
              else shape for shape in design["shapes"]]
    return {**design, "shapes": shapes}


def render_design(source: Source, title: str = "", carry: bool = False, shared: bool = False) -> str:
    """The page; `carry` its pictures inside (the exports); `shared` its code as the kind's shared files
    (page_code(), kind_code.py), else inline."""
    design = load(source)
    if carry:
        design = _carried(design, source)
    name = title.strip() or "Design"
    body = (f'<main class="design"><h1 class="visually-hidden">{escape(name)}</h1>{toolbar(design)}'
            f'{token_sheet(design)}<div class="design-body"><div class="stage">{design_svg(design)}</div>'
            f'{inspect_panel()}</div><p class="hint muted" data-t="{_a(HINT)}">{escape(HINT)}</p></main>')
    data = json_island(json.dumps(design, ensure_ascii=False))
    return kind_code.page(page_code(), name, body, data, standalone=not shared)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every design page (kind_code.py): its scripts and labels and its style sheet; the
    same bytes for every design."""
    scripts = ("office.js", "readable_view.js", "asset_address.js", "picture_files.js", "design_tokens.js",
               "design_view.js", "design_inspect.js", "design.js")
    return kind_code.build("design", "\n".join(asset(name) for name in scripts),
                           asset("office.css") + asset("design.css"), LABELS)


def render(source: Source, title: str = "") -> Files:
    files = kept_sources(source)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_design(source, title, shared=True).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    if ENTRY not in source:
        return [f"a design needs {ENTRY} (its shapes; an empty canvas is {{\"shapes\": []}})"]
    value, problems = json_problems(text_of(source, ENTRY), ENTRY)
    if problems:
        return problems
    if not isinstance(value, dict) or not isinstance(value.get("shapes", []), list):
        return [f"{ENTRY}: an object with a shapes list"]
    shapes = value.get("shapes", [])
    found = [f"shape {index + 1}: type must be one of {', '.join(SHAPE_TYPES)}"
             for index, shape in enumerate(shapes) if not isinstance(shape, dict) or shape.get("type") not in SHAPE_TYPES]
    if len(shapes) > MAX_SHAPES:
        found.append(f"{len(shapes)} shapes: at most {MAX_SHAPES}")
    if "tokens" in value and not isinstance(value["tokens"], dict):
        found.append(f"{ENTRY}: tokens is an object of groups ({', '.join(design_tokens.GROUPS)})")
    return size_problems(source) + found


def _json(source: Source, title: str) -> bytes:
    return json.dumps(saved(load(source)), ensure_ascii=False, indent=2).encode("utf-8")


def _drawing(source: Source) -> str:
    return design_svg(load(source), standalone=True, source=source)


def _png(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.svg import rasterize
    return rasterize(_drawing(source), f"{slug(title or 'design')}.png")


def _pdf(source: Source, title: str) -> ExportResult:
    design = load(source)
    width, height = design["width"], design["height"]
    html = page(title or "Design", _drawing(source),
                f"@page {{ size: {width}px {height}px; margin: 0; }} html, body {{ margin: 0; background: #fff; }} "
                "svg { display: block; width: 100vw; height: auto; }")
    return html_to_pdf(html, f"{slug(title or 'design')}.pdf")


def _zip(source: Source, title: str) -> ExportResult:
    design = load(source)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("design.json", _json(source, title))
        archive.writestr("design.svg", _drawing(source))
        archive.writestr("index.html", render_design(source, title, carry=True))
        tokens = design_tokens.merge(design.get("imported", {}), design.get("tokens", {}))
        if tokens:
            archive.writestr("tokens.json", json.dumps(tokens, ensure_ascii=False, indent=2))
    return ExportResult(True, f"{slug(title or 'design')}.zip", "application/zip", out.getvalue())


EXPORTS = {
    "json": text_export("json", "application/json", _json),
    "svg": text_export("svg", "image/svg+xml", lambda source, title: _drawing(source).encode("utf-8")),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_design(source, title, carry=True).encode("utf-8")),
    "png": Export("png", "image/png", _png),
    "pdf": Export("pdf", PDF_MEDIA_TYPE, _pdf, missing_pdf_tool),
    "zip": Export("zip", "application/zip", _zip),
}

# pictures added in the page go to the AppliCE's asset store (files.add), also for a design made before
CAPABILITIES = {"files": True}

KIND = Kind("design", ENTRY, render, validate, EXPORTS,
            "a free canvas of shapes, text and pictures with design tokens (a design system too), edited in the page "
            "and saved as a new version; png, pdf, svg and zip exports", capabilities=CAPABILITIES)
