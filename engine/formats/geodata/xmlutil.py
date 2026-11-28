"""
XML helpers of the GPX / KML / TCX readers and writers.

Reading goes through engine/knowledge/format_safety.safe_xml (entity declarations and internal DTD subsets refused,
size bounded, ElementTree never loads external entities); names are matched by their local part, so the many
namespace versions in the wild (GPX 1.0 / 1.1, KML 2.1 / 2.2 / OGC, Garmin extensions v1 / v2) read the same.
Writing builds the text with escaping of every value (no templates with raw user text).
"""

from __future__ import annotations

from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

from engine.formats.geodata.model import GeoError


def parse(data: bytes, what: str) -> ElementTree.Element:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        return safe_xml(data)
    except UnsafeDocument as exc:
        raise GeoError(f"{what} refused: {exc}") from exc
    except ElementTree.ParseError as exc:
        raise GeoError(f"{what} is not valid XML: {exc}") from exc


def local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def children(element, name: str) -> list:
    return [c for c in element if local(c.tag) == name]


def child(element, name: str):
    return next((c for c in element if local(c.tag) == name), None)


def descendants(element, name: str):
    return (e for e in element.iter() if local(e.tag) == name)


def text_of(element, name: str) -> str:
    found = child(element, name)
    return (found.text or "").strip() if found is not None else ""


def path_text(element, *names: str) -> str:
    for name in names:
        if element is None:
            return ""
        element = child(element, name)
    return (element.text or "").strip() if element is not None else ""


def tag(name: str, value, **attrs) -> str:
    """<name attr="...">escaped value</name>."""
    attributes = "".join(f" {key}={quoteattr(str(v))}" for key, v in attrs.items() if v is not None)
    return f"<{name}{attributes}>{escape(str(value))}</{name}>"


__all__ = ["child", "children", "descendants", "escape", "local", "parse", "path_text", "quoteattr", "tag", "text_of"]
