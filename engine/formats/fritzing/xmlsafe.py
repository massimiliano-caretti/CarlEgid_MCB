"""
A located XML tree for Fritzing files: every element knows the byte offsets of its start and end tags in the source.

The reader walks the tree; the editor (writer.py) uses the offsets to splice its changes into the ORIGINAL bytes, so
everything it does not touch (formatting, attribute order, comments, the escaped HTML of the notes) stays
byte-for-byte as Fritzing wrote it.

Untrusted input: no DTD ever reaches the parser. A DOCTYPE or ENTITY declaration anywhere is refused (Fritzing never
writes one: the HTML of a note is escaped, "&lt;!DOCTYPE"), the expat handlers refuse them again, UTF-16/32 documents
(where the byte check would not see them) are refused, and the size and the element count are bounded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from xml.parsers import expat

MAX_XML_BYTES = 64 * 1024 * 1024
MAX_ELEMENTS = 2_000_000
DTD_MARKUP = re.compile(rb"<!(DOCTYPE|ENTITY)", re.IGNORECASE)


class FritzingError(ValueError):
    """The file cannot be read or edited (the text says why)."""


@dataclass(eq=False)
class Node:
    tag: str
    attrs: dict[str, str]
    parent: "Node | None" = None
    children: list["Node"] = field(default_factory=list)
    text: str = ""                      # character data directly inside the element
    start: int = 0                      # offset of "<" of the start tag
    start_end: int = 0                  # offset just after the ">" of the start tag
    end_start: int = 0                  # offset of "</" (== start_end for an empty element <a/>)
    end: int = 0                        # offset just after the end tag
    self_closing: bool = False

    def child(self, tag: str) -> "Node | None":
        return next((c for c in self.children if c.tag == tag), None)

    def all(self, tag: str) -> list["Node"]:
        return [c for c in self.children if c.tag == tag]

    def iter(self, tag: str | None = None):
        stack = [self]
        while stack:
            node = stack.pop()
            if tag is None or node.tag == tag:
                yield node
            stack.extend(reversed(node.children))

    def child_text(self, tag: str) -> str:
        found = self.child(tag)
        return found.text.strip() if found is not None else ""


def check_bytes(data: bytes, what: str = "XML") -> None:
    if len(data) > MAX_XML_BYTES:
        raise FritzingError(f"{what} too large ({len(data):,} bytes, limit {MAX_XML_BYTES:,})")
    head = data[:4]
    if head.startswith((b"\xff\xfe", b"\xfe\xff")) or (len(head) == 4 and b"\x00" in head):
        raise FritzingError(f"{what} in UTF-16/32 refused (Fritzing writes UTF-8)")
    if DTD_MARKUP.search(data):
        raise FritzingError(f"{what} with a DOCTYPE or entity declarations refused")


def _tag_end(data: bytes, start: int) -> int:
    """Offset just after the ">" closing the tag that starts at `start` (quotes respected)."""
    quote = 0
    i = start + 1
    size = len(data)
    while i < size:
        c = data[i]
        if quote:
            if c == quote:
                quote = 0
        elif c in (0x22, 0x27):
            quote = c
        elif c == 0x3E:
            return i + 1
        i += 1
    raise FritzingError("unterminated tag")


def parse(data: bytes, what: str = "XML") -> Node:
    """The located tree of `data` (FritzingError when it is refused or not well formed)."""
    check_bytes(data, what)
    parser = expat.ParserCreate()
    parser.buffer_text = True
    try:
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    except AttributeError:                      # very old expat bindings
        pass
    stack: list[Node] = []
    root: list[Node] = []
    count = [0]
    chunks: dict[int, list[str]] = {}         # character data per open element, joined when it closes (appending to
                                              # node.text each time copied the text again: quadratic on a long note)

    def refuse(*_args):
        raise FritzingError(f"{what} with a DOCTYPE or entity declarations refused")

    def start(tag, attrs):
        count[0] += 1
        if count[0] > MAX_ELEMENTS:
            raise FritzingError(f"{what} has too many elements (limit {MAX_ELEMENTS:,})")
        at = parser.CurrentByteIndex
        end = _tag_end(data, at)
        node = Node(tag, dict(attrs), stack[-1] if stack else None, start=at, start_end=end,
                    self_closing=data[end - 2:end] == b"/>")
        if stack:
            stack[-1].children.append(node)
        else:
            root.append(node)
        stack.append(node)

    def finish(tag):
        node = stack.pop()
        pieces = chunks.pop(id(node), None)
        if pieces:
            node.text = "".join(pieces)
        if node.self_closing:
            node.end_start = node.end = node.start_end
        else:
            node.end_start = parser.CurrentByteIndex
            node.end = _tag_end(data, node.end_start)

    def characters(text):
        if stack:
            chunks.setdefault(id(stack[-1]), []).append(text)

    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.UnparsedEntityDeclHandler = refuse
    parser.ExternalEntityRefHandler = refuse
    parser.StartElementHandler = start
    parser.EndElementHandler = finish
    parser.CharacterDataHandler = characters
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise FritzingError(f"{what} is not well formed: {exc}") from exc
    if not root:
        raise FritzingError(f"{what} is empty")
    return root[0]


def escape(text: str, quote: bool = True) -> str:
    text = str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace('"', "&quot;") if quote else text


def tag(name: str, attrs: dict[str, str], close: bool = True) -> str:
    rendered = "".join(f' {key}="{escape(value)}"' for key, value in attrs.items())
    return f"<{name}{rendered}{'/' if close else ''}>"
