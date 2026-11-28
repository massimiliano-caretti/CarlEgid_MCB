"""
Minimal edits of a Home.xml: the text is scanned once into its elements (tag, attributes with their value spans,
the element's whole span, parent), the edits change attributes, remove elements or add new ones, and only the
touched bytes are rewritten. Every untouched element, attribute, quote style, indentation and unknown attribute
stays exactly as Sweet Home 3D wrote it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from xml.sax.saxutils import escape, unescape

TAG = re.compile(r"<(/?)([A-Za-z_][\w.:-]*)((?:\s+[\w.:-]+\s*=\s*(?:'[^']*'|\"[^\"]*\"))*)\s*(/?)>")
ATTRIBUTE = re.compile(r"\s+([\w.:-]+)\s*=\s*('([^']*)'|\"([^\"]*)\")")
SKIPPED = re.compile(r"<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>|<!DOCTYPE[^>]*>", re.DOTALL)
ENTITIES = {"'": "&apos;", '"': "&quot;"}


class SpliceError(ValueError):
    """The Home.xml cannot be edited this way (the text says why)."""


@dataclass
class Element:
    tag: str
    start: int                         # the start tag's span in the text
    tag_end: int
    end: int                           # the whole element's end (= tag_end for a self-closing element)
    parent: "Element | None"
    # name -> (value, value start, value end, start of the attribute with the blank before it)
    attributes: dict[str, tuple[str, int, int, int]] = field(default_factory=dict)
    children: list["Element"] = field(default_factory=list)

    def get(self, name: str, default: str | None = None) -> str | None:
        found = self.attributes.get(name)
        return found[0] if found is not None else default


def scan(text: str) -> list[Element]:
    """Every element of the document in order (comments, processing instructions and CDATA skipped)."""
    masked = SKIPPED.sub(lambda m: " " * len(m.group(0)), text)
    elements: list[Element] = []
    stack: list[Element] = []
    for match in TAG.finditer(masked):
        closing, name, raw, self_closing = match.group(1), match.group(2), match.group(3), match.group(4)
        if closing:
            if not stack or stack[-1].tag != name:
                raise SpliceError(f"Home.xml is not well formed near </{name}>")
            stack.pop().end = match.end()
            continue
        parent = stack[-1] if stack else None
        element = Element(name, match.start(), match.end(), match.end(), parent)
        offset = match.start(3)
        for attribute in ATTRIBUTE.finditer(raw):
            group = 3 if attribute.group(3) is not None else 4
            element.attributes[attribute.group(1)] = (unescape(attribute.group(group), {"&apos;": "'", "&quot;": '"'}),
                                                      offset + attribute.start(group), offset + attribute.end(group),
                                                      offset + attribute.start())
        if parent is not None:
            parent.children.append(element)
        elements.append(element)
        if not self_closing:
            stack.append(element)
    if stack:
        raise SpliceError(f"Home.xml is not well formed: <{stack[-1].tag}> is never closed")
    return elements


def quote(value: str) -> str:
    return escape(str(value), ENTITIES)


def number(value: float) -> str:
    """A length or angle as Sweet Home 3D writes it (no exponent, no needless zeros)."""
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


class Splicer:
    """Edits collected on the original text, applied together by text()."""

    def __init__(self, text: str):
        self.original = text
        self.elements = scan(text)
        self.attribute_edits: dict[int, dict[str, str | None]] = {}     # element start -> name -> value (None: drop)
        self.removed: list[tuple[int, int]] = []
        self.added: list[str] = []
        self.root = next((e for e in self.elements if e.parent is None), None)
        if self.root is None or self.root.tag != "home":
            raise SpliceError("Home.xml has no <home> element")

    def set(self, element: Element, name: str, value) -> None:
        text = value if isinstance(value, str) or value is None else number(value)
        self.attribute_edits.setdefault(element.start, {})[name] = text

    def value(self, element: Element, name: str) -> str | None:
        """The attribute as edited so far (the original when untouched)."""
        edits = self.attribute_edits.get(element.start, {})
        return edits[name] if name in edits else element.get(name)

    def remove(self, element: Element) -> None:
        """The element (and its children) removed, with the indentation of its line."""
        start, end = element.start, element.end
        line_start = self.original.rfind("\n", 0, start) + 1
        if not self.original[line_start:start].strip():
            start = line_start - (1 if line_start > 0 else 0)
        self.removed.append((start, end))

    def add(self, markup: str) -> None:
        """A new element appended at the end of <home>."""
        self.added.append(markup)

    def element_text(self, element: Element) -> str:
        """The element's markup with the attribute edits made to its own start tag so far."""
        edits = self.attribute_edits.get(element.start)
        tag = self._tag(element, edits) if edits else self.original[element.start:element.tag_end]
        return tag + self.original[element.tag_end:element.end]

    def _tag(self, element: Element, edits: dict[str, str | None]) -> str:
        cuts = []
        for name, new in edits.items():
            found = element.attributes.get(name)
            if found is None:
                continue
            _, value_start, value_end, attr_start = found
            if new is None:                                      # the whole " name='value'" goes
                cuts.append((attr_start, value_end + 1, ""))
            else:
                cuts.append((value_start, value_end, quote(new)))
        tag = self.original[element.start:element.tag_end]
        for start, end, replacement in sorted(cuts, reverse=True):
            tag = tag[:start - element.start] + replacement + tag[end - element.start:]
        extra = "".join(f" {name}='{quote(new)}'" for name, new in edits.items()
                        if new is not None and name not in element.attributes)
        if extra:
            closing = 2 if tag.endswith("/>") else 1
            body = tag[:-closing].rstrip()
            tag = body + extra + tag[len(tag) - closing:]
        return tag

    def text(self) -> str:
        replacements: list[tuple[int, int, str]] = list((start, end, "") for start, end in self.removed)
        removed = sorted(self.removed)
        for element in self.elements:
            edits = self.attribute_edits.get(element.start)
            if edits and not any(a <= element.start < b for a, b in removed):
                replacements.append((element.start, element.tag_end, self._tag(element, edits)))
        if self.added:
            close = self.original.rfind("</home>")
            if close < 0:
                raise SpliceError("Home.xml has no </home>")
            replacements.append((close, close, "".join(f"  {markup}\n" for markup in self.added)))
        text = self.original
        for start, end, replacement in sorted(replacements, key=lambda item: (item[0], item[1]), reverse=True):
            text = text[:start] + replacement + text[end:]
        return text
