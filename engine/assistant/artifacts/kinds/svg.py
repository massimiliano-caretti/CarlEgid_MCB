"""
The svg kind: image.svg shown centred on a page, sanitised first. The engine's SVG sanitiser
(engine/formats/graphics/svg: entity declarations refused, scripts / handlers / external references / CSS imports
removed) runs, and then this kind's stricter pass for an SVG written INLINE into a page. That pass keeps only SVG elements
(foreignObject, HTML and other namespaces dropped), keeps title / desc as text only, drops animations that would set an
address or a handler, drops attributes of other namespaces and xml:base, and keeps a link only when it is internal (#id).

  sanitize(text)   (safe SVG text, things removed); ValueError when the text is not an SVG
  render           {"index.html": the page with the sanitised SVG inline, "image.svg" kept as given}; the page is a
                   viewer (assets/svg_view.js, which never changes the drawing nor its box div.svg-view, the part a
                   live version changes in place, live_pages.MORPH_SCOPES): zoom (buttons,
                   Ctrl+wheel or a pinch, + - 0 1), pan (a drag, the wheel), the background behind it (a transparent
                   checkerboard, white or dark) and its size
  EXPORTS          svg (the sanitised SVG), html (the page), png (engine/formats/graphics/svg.render_png: the headless
                   browser when installed, else CarlEgid's built-in rasterizer of the basic shapes), mp4 (its
                   animation recorded by page_media.py)
"""

from __future__ import annotations

import asyncio
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export)
from engine.assistant.artifacts.kinds import kind_code
from engine.assistant.artifacts.kinds.office_icons import icon
from engine.assistant.artifacts.kinds.theme import page
from engine.core.i18n import mark

ENTRY = "image.svg"
PNG_TIMEOUT_S = 90
XML_NS = "http://www.w3.org/XML/1998/namespace"

ALLOWED = frozenset((
    "svg g defs symbol use switch a title desc metadata path rect circle ellipse line polyline polygon text tspan "
    "textPath image style linearGradient radialGradient stop pattern clipPath mask marker filter view "
    "animate animateTransform animateMotion set mpath "
    "feBlend feColorMatrix feComponentTransfer feComposite feConvolveMatrix feDiffuseLighting feDisplacementMap "
    "feDistantLight feDropShadow feFlood feFuncA feFuncB feFuncG feFuncR feGaussianBlur feImage feMerge feMergeNode "
    "feMorphology feOffset fePointLight feSpecularLighting feSpotLight feTile feTurbulence").split())
TEXT_ONLY = frozenset(("title", "desc", "style"))
ANIMATIONS = frozenset(("animate", "animateTransform", "animateMotion", "set"))
_UNSAFE_VALUE = ("javascript:", "vbscript:", "data:text", "data:application")

SVG_CSS = """main.svg-view { min-height: 100vh; display: flex; align-items: center; justify-content: center;
  padding: 24px 16px; }
main.svg-view > svg { max-width: 100%; max-height: calc(100vh - 48px); height: auto; }
@media print { main.svg-view { min-height: 0; padding: 0; } }
"""
LABELS = (mark("Zoom in"), mark("Zoom out"), mark("Zoom to fit"), mark("Actual size (100%)"), mark("Backdrop"),
          mark("Transparent (checkerboard)"), mark("White"), mark("Dark"), mark("{width} × {height} px"),
          mark("Picture"))
_LENGTH = re.compile(r"^\s*([0-9]*\.?[0-9]+(?:e[+-]?[0-9]+)?)\s*(px|pt|pc|mm|cm|in)?\s*$", re.IGNORECASE)
_PX = {"": 1.0, "px": 1.0, "pt": 96 / 72, "pc": 16.0, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0}


def _local(name: str) -> tuple[str, str]:
    if name.startswith("{"):
        namespace, _, local = name[1:].partition("}")
        return namespace, local
    return "", name


def _strict(root) -> int:
    """The inline-page pass over an already-sanitised tree (in place); returns how many things were removed."""
    from engine.formats.graphics.svg.parse import SVG_NS, XLINK_NS

    removed = 0
    for parent in list(root.iter()):
        _, parent_tag = _local(parent.tag) if isinstance(parent.tag, str) else ("", "")
        previous = None
        for child in list(parent):
            namespace, tag = _local(child.tag) if isinstance(child.tag, str) else ("", "")
            if namespace not in (SVG_NS, "") or tag not in ALLOWED or parent_tag in TEXT_ONLY:
                if child.tail:                    # the text after a removed element stays
                    if previous is None:
                        parent.text = (parent.text or "") + child.tail
                    else:
                        previous.tail = (previous.tail or "") + child.tail
                parent.remove(child)
                removed += 1
            else:
                previous = child
    for element in root.iter():
        _, tag = _local(element.tag)
        for name in list(element.attrib):
            namespace, attribute = _local(name)
            value = "".join(element.attrib[name].split()).lower()     # browsers drop tabs / newlines in URLs
            if (namespace not in ("", XLINK_NS, XML_NS) or (namespace == XML_NS and attribute not in ("space", "lang"))
                    or attribute.lower().startswith("on") or any(mark in value for mark in _UNSAFE_VALUE)
                    or (attribute == "href" and tag in ("a", "use") and not value.startswith("#"))):
                del element.attrib[name]
                removed += 1
        target = element.get("attributeName", "").strip().lower()
        if tag in ANIMATIONS and (target.endswith("href") or target.startswith("on") or target in ("src", "style")):
            element.attrib.clear()
            element.set("attributeName", "x-removed")
            removed += 1
    return removed


def _serialize(element, xlink: list[bool]) -> str:
    """The element as SVG text (XML, so also valid inline in HTML); xlink[0] set when an xlink: attribute is used."""
    from html import escape

    from engine.formats.graphics.svg.parse import XLINK_NS

    _, tag = _local(element.tag)
    attributes = []
    for name, value in element.attrib.items():
        namespace, attribute = _local(name)
        if namespace == XLINK_NS:
            xlink[0] = True
            attribute = "xlink:" + attribute
        elif namespace == XML_NS:
            attribute = "xml:" + attribute
        attributes.append(f' {attribute}="{escape(value, quote=True)}"')
    inner = escape(element.text or "", quote=False)
    inner += "".join(_serialize(child, xlink) + escape(child.tail or "", quote=False) for child in element)
    return f"<{tag}{''.join(attributes)}>{inner}</{tag}>"


def sanitize(text: str | bytes) -> tuple[str, int]:
    """(safe inline SVG, things removed); ValueError when the text is not a readable SVG."""
    from engine.formats.graphics import GraphicsError
    from engine.formats.graphics.svg import parse_svg, sanitize_tree

    try:
        root = parse_svg(text)
    except GraphicsError as error:
        raise ValueError(str(error)) from None
    removed = sanitize_tree(root) + _strict(root)
    xlink = [False]
    body = _serialize(root, xlink)
    names = ' xmlns="http://www.w3.org/2000/svg"' + (' xmlns:xlink="http://www.w3.org/1999/xlink"' if xlink[0] else "")
    return "<svg" + names + body[len("<svg"):], removed


def validate(source: Source) -> list[str]:
    if ENTRY not in source:
        return [f"an svg artifact needs {ENTRY} (the SVG image)"] + size_problems(source)
    problems = size_problems(source)
    if problems:
        return problems
    try:
        sanitize(source[ENTRY])
    except ValueError as error:
        return [f"{ENTRY}: {error}"]
    return []


def natural_size(safe: str) -> tuple[float, float] | None:
    """The drawing's own size in CSS px: its width and height (px, pt, pc, mm, cm, in), else its viewBox's; None when
    it gives neither (a percentage is not a size)."""
    head = safe[:safe.find(">") + 1]
    found = {name: re.search(rf'\s{name}="([^"]*)"', head) for name in ("width", "height", "viewBox")}
    sides = [_LENGTH.match(found[name].group(1)) if found[name] else None for name in ("width", "height")]
    box = found["viewBox"].group(1).replace(",", " ").split() if found["viewBox"] else []
    try:
        view = [float(n) for n in box] if len(box) == 4 else []
    except ValueError:
        view = []
    def px(found: re.Match | None) -> float:
        return float(found.group(1)) * _PX[(found.group(2) or "").lower()] if found else 0.0
    width = px(sides[0]) or (view[2] if view else 0)
    height = px(sides[1]) or (view[3] if view else 0)
    if width > 0 and height > 0:
        return width, height
    return None


def _toolbar(size: tuple[float, float] | None) -> str:
    def tool(action: str, label: str, inner: str, extra: str = "") -> str:
        return (f'<button type="button" data-action="{action}" data-t-title="{label}" data-t-label="{label}" '
                f'title="{label}" aria-label="{label}"{extra}>{inner}</button>')
    backgrounds = "".join(tool("bg-" + name, label, "", f' class="bg-swatch bg-{name}" aria-pressed="{str(on).lower()}"')
                          for name, label, on in (("check", "Transparent (checkerboard)", True),
                                                  ("white", "White", False), ("dark", "Dark", False)))
    width, height = (f"{n:g}" for n in (round(size[0], 2), round(size[1], 2))) if size else ("", "")
    shown = (f'<span class="svg-size" data-t="{{width}} × {{height}} px" data-width="{width}" data-height="{height}">'
             f'{f"{width} × {height} px" if size else ""}</span>')
    return ('<div class="svg-tools" role="toolbar" data-t-label="Picture" aria-label="Picture">'
            + tool("zoom-out", "Zoom out", icon("minus"))
            + tool("zoom-actual", "Actual size (100%)", "100%", ' class="zoom-level" aria-live="polite"')
            + tool("zoom-in", "Zoom in", icon("plus")) + tool("fit", "Zoom to fit", icon("fit"))
            + f'<span class="svg-sep"></span><span class="svg-bgs" role="group" data-t-label="Backdrop" '
            f'aria-label="Backdrop">{backgrounds}</span>{shown}</div>')


def render_page(source: Source, title: str = "", for_export: bool = False, shared: bool = False) -> str:
    """The viewer page; `for_export` (the mp4 recording) the drawing alone, as the page always was; `shared` the
    viewer's code as the kind's shared files (page_code(), kind_code.py), else inline."""
    safe, _ = sanitize(source.get(ENTRY) or "")
    if for_export:
        return page(title.strip() or "Image", f'<main class="svg-view">\n{safe}\n</main>', SVG_CSS)
    body = (f'{_toolbar(natural_size(safe))}<main class="svg-viewer bg-check" tabindex="0">'
            f'<div class="svg-frame"><div class="svg-view">\n{safe}\n</div></div></main>')
    return kind_code.page(page_code(), title.strip() or "Image", body, standalone=not shared)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every picture's viewer page (kind_code.py): its scripts and labels and its style
    sheet; the same bytes for every picture."""
    return kind_code.build("svg", asset("applice_kit.js") + "\n" + asset("svg_view.js"),
                           SVG_CSS + asset("svg_view.css"), LABELS, common=False)


def render(source: Source, title: str = "") -> Files:
    files = kept_sources(source)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, shared=True).encode("utf-8")
    return files


def rasterize(safe_svg: str, filename: str) -> ExportResult:
    """An already-safe SVG as PNG bytes (the whiteboard's png export uses it too)."""
    from engine.formats.graphics import GraphicsError
    from engine.formats.graphics.svg import render_png

    with tempfile.TemporaryDirectory(prefix="carlegid-artifact-svg-") as folder:
        target = Path(folder) / "image.png"
        try:                 # its own thread and event loop: the export may be called from inside a running loop
            with ThreadPoolExecutor(1) as pool:
                pool.submit(asyncio.run, render_png(safe_svg, target)).result(timeout=PNG_TIMEOUT_S)
        except (GraphicsError, OSError, ValueError, TimeoutError) as error:
            return ExportResult(False, message=f"PNG export failed: {error}")
        if not target.is_file():
            return ExportResult(False, message="PNG export produced no file")
        return ExportResult(True, filename, "image/png", target.read_bytes())


def _png(source: Source, title: str) -> ExportResult:
    return rasterize(sanitize(source.get(ENTRY) or "")[0], f"{slug(title or 'image')}.png")


def _mp4(source: Source, title: str) -> ExportResult:
    """The image's animation (SMIL or CSS) as a video (page_media.py)."""
    from engine.assistant.artifacts.kinds.page_media import page_mp4
    return page_mp4({"index.html": render_page(source, title, for_export=True).encode("utf-8")},
                    f"{slug(title or 'image')}.mp4")


EXPORTS = {
    "svg": text_export("svg", "image/svg+xml", lambda source, title: sanitize(source.get(ENTRY) or "")[0].encode()),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "png": Export("png", "image/png", _png),
    "mp4": Export("mp4", "video/mp4", _mp4),
}

KIND = Kind("svg", ENTRY, render, validate, EXPORTS, "An SVG image (image.svg), sanitised and shown centred")
