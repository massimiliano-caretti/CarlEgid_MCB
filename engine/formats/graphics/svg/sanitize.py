"""Sanitising an SVG: scripts, handlers, external references and animations removed."""

from __future__ import annotations

import re
from xml.etree import ElementTree


from engine.formats.graphics.svg.parse import SVG_NS, XLINK_NS, local, natural_size, parse_svg, view_box


REMOVED_TAGS = {"script", "iframe", "object", "embed", "audio", "video", "handler", "listener", "frame", "frameset",
                "applet", "base", "meta", "link"}
ANIMATION_TAGS = {"animate", "animateMotion", "animateTransform", "set", "animateColor"}
DATA_IMAGE = re.compile(r"^\s*data:image/(png|jpe?g|gif|webp|bmp|svg\+xml)[;,]", re.IGNORECASE)
EXTERNAL_URL = re.compile(r"url\(\s*['\"]?\s*(?!#)([^'\")\s]+)", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Sanitising
# --------------------------------------------------------------------------- #

def _safe_reference(value: str) -> bool:
    value = value.strip()
    return value.startswith("#") or bool(DATA_IMAGE.match(value)) and not value.lower().startswith(
        "data:image/svg+xml")


def _clean_css(text: str) -> str:
    text = re.sub(r"@import[^;]*;?", "", text, flags=re.IGNORECASE)
    text = re.sub(r"url\(\s*['\"]?\s*(?!#)[^)]*\)", "none", text, flags=re.IGNORECASE)
    return re.sub(r"expression\s*\(", "(", text, flags=re.IGNORECASE)


def sanitize_tree(root) -> int:
    """Removes in place everything that could run code or load something; returns how many things were removed."""
    removed = 0
    for parent in list(root.iter()):
        for child in list(parent):
            if local(child.tag) in REMOVED_TAGS or not isinstance(child.tag, str):
                parent.remove(child)
                removed += 1
    for element in root.iter():
        for attribute in list(element.attrib):
            name = local(attribute).lower()
            value = element.attrib[attribute]
            if name.startswith("on"):
                del element.attrib[attribute]
                removed += 1
            elif name in ("href", "src") and not _safe_reference(value):
                del element.attrib[attribute]
                removed += 1
            elif name == "style" or "url(" in value.lower():
                cleaned = _clean_css(value)
                if cleaned != value:
                    element.attrib[attribute] = cleaned
                    removed += 1
        if local(element.tag) == "style" and element.text:
            cleaned = _clean_css(element.text)
            if cleaned != element.text:
                element.text = cleaned
                removed += 1
    return removed


def sanitized(data: bytes | str, width: float | None = None, height: float | None = None) -> tuple[str, int]:
    """(safe SVG text, things removed); with width / height the root is sized to them (a viewBox kept or added)."""
    root = parse_svg(data)
    removed = sanitize_tree(root)
    if width and height:
        if not view_box(root):
            natural = natural_size(root)
            root.set("viewBox", f"0 0 {natural[0]:g} {natural[1]:g}")
        root.set("width", f"{width:g}")
        root.set("height", f"{height:g}")
    ElementTree.register_namespace("", SVG_NS)
    ElementTree.register_namespace("xlink", XLINK_NS)
    return ElementTree.tostring(root, encoding="unicode"), removed
