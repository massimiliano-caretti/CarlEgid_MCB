"""What an SVG holds (SvgInfo) and its description."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import guarded

from engine.formats.graphics.svg.parse import INKSCAPE_NS, href_of, local, natural_size, parse_svg, svg_bytes, view_box
from engine.formats.graphics.svg.sanitize import ANIMATION_TAGS, DATA_IMAGE, EXTERNAL_URL


MAX_TEXT_ITEMS = 200


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

@dataclass
class SvgInfo:
    width: float = 0.0
    height: float = 0.0
    width_attr: str = ""
    height_attr: str = ""
    view_box: tuple | None = None
    elements: Counter = field(default_factory=Counter)
    title: str = ""
    description: str = ""
    texts: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    fonts: list[str] = field(default_factory=list)
    embedded_images: list[str] = field(default_factory=list)       # "png 12,345 bytes"
    external_refs: list[str] = field(default_factory=list)
    scripts: int = 0
    external_scripts: list[str] = field(default_factory=list)
    event_handlers: Counter = field(default_factory=Counter)
    foreign_objects: int = 0
    animations: int = 0
    css_animations: bool = False
    generator: str = ""

    @property
    def total(self) -> int:
        return sum(self.elements.values())


def _text_of(element) -> str:
    return " ".join(" ".join(element.itertext()).split())


@guarded
def read_svg_data(data: bytes) -> SvgInfo:
    root = parse_svg(data)
    info = SvgInfo()
    info.width, info.height = natural_size(root)
    info.width_attr, info.height_attr = root.get("width") or "", root.get("height") or ""
    info.view_box = view_box(root)
    text_head = data[:4096].decode("utf-8", errors="ignore")
    generator = re.search(r"Generator:\s*([^\n>-]{3,80})", text_head) or re.search(
        r"<!--\s*(Created with [^\n>-]{3,80})", text_head)
    if generator:
        info.generator = generator.group(1).strip()
    elif root.get(f"{{{INKSCAPE_NS}}}version"):
        info.generator = f"Inkscape {root.get(f'{{{INKSCAPE_NS}}}version')}"
    fonts: Counter = Counter()
    for element in root.iter():
        name = local(element.tag)
        if not name:
            continue
        info.elements[name] += 1
        for attribute, value in element.attrib.items():
            attr = local(attribute)
            if attr.lower().startswith("on"):
                info.event_handlers[attr.lower()] += 1
            if attr == "font-family":
                fonts[value.strip()] += 1
            if attr == "style":
                for family in re.findall(r"font-family\s*:\s*([^;]+)", value):
                    fonts[family.strip()] += 1
                for url in EXTERNAL_URL.findall(value):
                    info.external_refs.append(url[:160])
        reference = href_of(element)
        if name == "script":
            info.scripts += 1
            if reference:
                info.external_scripts.append(reference[:160])
        elif name == "image" and reference:
            match = DATA_IMAGE.match(reference)
            if match:
                payload = reference.split(",", 1)[-1]
                size = len(payload) * 3 // 4 if ";base64" in reference[:64] else len(payload)
                info.embedded_images.append(f"{match.group(1).lower()} {size:,} bytes")
            elif reference.startswith("#"):
                pass
            else:
                info.external_refs.append(reference[:160])
        elif reference and not reference.startswith("#") and name in ("use", "feImage", "a", "tref", "textPath",
                                                                      "pattern", "linearGradient", "radialGradient"):
            if name == "a":
                pass                              # a hyperlink is not loaded when the picture is drawn
            else:
                info.external_refs.append(reference[:160])
        if name == "foreignObject":
            info.foreign_objects += 1
        elif name in ANIMATION_TAGS:
            info.animations += 1
        elif name == "style":
            css = element.text or ""
            info.external_refs += [m[:160] for m in re.findall(r"@import\s+(?:url\()?['\"]?([^'\");\s]+)", css)]
            info.external_refs += [m[:160] for m in EXTERNAL_URL.findall(css)]
            info.css_animations = info.css_animations or "@keyframes" in css
            fonts.update(f.strip() for f in re.findall(r"font-family\s*:\s*([^;}]+)", css))
        elif name == "title" and not info.title:
            info.title = _text_of(element)[:200]
        elif name == "desc" and not info.description:
            info.description = _text_of(element)[:400]
        elif name == "g" and element.get(f"{{{INKSCAPE_NS}}}groupmode") == "layer":
            info.layers.append(element.get(f"{{{INKSCAPE_NS}}}label") or element.get("id") or "(unnamed)")
        if name == "text" and len(info.texts) < MAX_TEXT_ITEMS:
            text = _text_of(element)
            if text:
                info.texts.append(text[:300])
    info.fonts = [name for name, _ in fonts.most_common(12)]
    info.external_refs = list(dict.fromkeys(info.external_refs))[:40]
    return info


def read_svg(path: Path) -> SvgInfo:
    return read_svg_data(svg_bytes(path))


def _size_text(info: SvgInfo) -> str:
    text = f"{info.width:g}x{info.height:g} px"
    given = " x ".join(v for v in (info.width_attr, info.height_attr) if v)
    if given and given.replace(" x ", "x") != f"{info.width:g}x{info.height:g}":
        text += f" (width/height {given})"
    if info.view_box:
        text += ", viewBox " + " ".join(f"{v:g}" for v in info.view_box)
    return text


def describe(path: Path, info: SvgInfo | None = None) -> str:
    info = info or read_svg(path)
    lines = [f"SVG image {Path(path).name}: {_size_text(info)}, {info.total} elements"
             + (f", made with {info.generator}" if info.generator else "") + "."]
    if info.title:
        lines.append(f"Title: {info.title}")
    if info.description:
        lines.append(f"Description: {info.description}")
    shapes = ", ".join(f"{name} {count}" for name, count in info.elements.most_common() if name not in ("svg",))
    lines.append(f"Elements: {shapes[:900]}")
    if info.layers:
        lines.append(f"Layers ({len(info.layers)}): " + ", ".join(info.layers[:40]))
    if info.fonts:
        lines.append("Fonts: " + ", ".join(info.fonts))
    if info.texts:
        lines.append(f"Text ({len(info.texts)} text elements):")
        lines += [f"  - {text}" for text in info.texts[:60]]
        if len(info.texts) > 60:
            lines.append(f"  ... {len(info.texts) - 60} more")
    if info.embedded_images:
        lines.append(f"Embedded images ({len(info.embedded_images)}): " + ", ".join(info.embedded_images[:12]))
    if info.external_refs:
        lines.append(f"External references ({len(info.external_refs)}, NOT loaded when drawn): "
                     + ", ".join(info.external_refs[:12]))
    if info.scripts or info.event_handlers:
        handlers = ", ".join(f"{name} {count}" for name, count in info.event_handlers.most_common(8))
        lines.append(f"Scripts: {info.scripts} <script> elements"
                     + (f" ({len(info.external_scripts)} external: {', '.join(info.external_scripts[:4])})"
                        if info.external_scripts else "")
                     + (f"; event handlers: {handlers}" if handlers else "")
                     + ". CarlEgid never runs them (removed before drawing).")
    if info.foreign_objects:
        lines.append(f"foreignObject (embedded HTML): {info.foreign_objects}")
    if info.animations or info.css_animations:
        lines.append("Animated: " + ", ".join(filter(None, [f"{info.animations} SMIL animation elements"
                                                             if info.animations else "",
                                                             "CSS keyframes" if info.css_animations else ""]))
                     + " (the PNG shows the first state).")
    return "\n".join(lines)


def short_description(path: Path) -> str:
    info = read_svg(path)
    parts = [f"SVG {info.width:g}x{info.height:g}", f"{info.total} elements"]
    if info.texts:
        parts.append(f"text: {info.texts[0][:60]}")
    if info.embedded_images:
        parts.append(f"{len(info.embedded_images)} embedded images")
    if info.external_refs:
        parts.append(f"{len(info.external_refs)} external references")
    if info.scripts or info.event_handlers:
        parts.append("contains scripts (never run)")
    return ", ".join(parts)
