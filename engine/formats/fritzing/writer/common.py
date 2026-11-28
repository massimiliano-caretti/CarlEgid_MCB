"""Constants of the Fritzing writer and the byte splicer of the original .fz."""

from __future__ import annotations


from engine.formats.fritzing.xmlsafe import FritzingError, Node


WIRE_PATH = ":/resources/parts/core/wire.fzp"
NOTE_PATH = ":/resources/parts/core/note.fzp"
DEFAULT_VERSION = "0.9.3b"
# Wire / trace style per view: layer, wireFlags (Fritzing's ViewGeometry: normal 64, schematic trace 128, pcb trace 4)
WIRE_STYLE = {
    "breadboard": ("breadboardWire", 64, {"mils": "22.2222", "color": "#418dd9", "opacity": "1", "banded": "0"}),
    "schematic": ("schematicTrace", 128, {"mils": "9.7222", "color": "#404040", "opacity": "1", "banded": "0"}),
    "pcb": ("copper0trace", 4, {"mils": "24", "color": "#f7bd13", "opacity": "1", "banded": "0"}),
}
NOTE_LAYER = {"breadboard": "breadboardNote", "schematic": "schematicNote", "pcb": "pcbNote"}
WIRE_Z = {"breadboard": 3.5, "schematic": 5.5, "pcb": 6.5}
PART_Z = {"breadboard": 2.5, "schematic": 2.5, "pcb": 1.5}
# Properties that select ANOTHER part in Fritzing's library (it swaps the module when they change in the Inspector):
# written as asked, but Fritzing may not follow them
SWAPPING_PROPERTIES = {"package", "family", "color", "colour", "form", "type", "pins", "shape", "size", "layers",
                       "pin spacing", "footprint", "mounting"}
MAX_OPERATIONS = 200


# --------------------------------------------------------------------------- #
# Byte splicing
# --------------------------------------------------------------------------- #

class Splicer:
    def __init__(self, data: bytes):
        self.data = data
        self.changes: list[tuple[int, int, int, bytes]] = []

    def replace(self, start: int, end: int, text: str | bytes) -> None:
        payload = text.encode("utf-8") if isinstance(text, str) else text
        self.changes.append((start, end, len(self.changes), payload))

    def insert(self, position: int, text: str) -> None:
        self.replace(position, position, text)

    def apply(self) -> bytes:
        ordered = sorted(self.changes, key=lambda c: (c[0], c[2]), reverse=True)
        out = self.data
        limit = len(out) + 1
        for start, end, _, payload in ordered:
            if end > limit:
                raise FritzingError("internal error: overlapping edits")
            out = out[:start] + payload + out[end:]
            limit = start
        return out


def _line_indent(data: bytes, position: int) -> str:
    line_start = data.rfind(b"\n", 0, position) + 1
    prefix = data[line_start:position]
    return prefix.decode("utf-8", "replace") if not prefix.strip() else ""


def _unit(data: bytes, node: Node) -> str:
    own = _line_indent(data, node.start)
    for child in node.children:
        inner = _line_indent(data, child.start)
        if len(inner) > len(own):
            return inner[len(own):]
    parent = node.parent
    if parent is not None:
        outer = _line_indent(data, parent.start)
        if len(own) > len(outer):
            return own[len(outer):]
    return "    "


def _block(lines: list[str], indent: str) -> str:
    return ("\n" + indent).join(lines)


def append_child(splicer: Splicer, node: Node, lines: list[str]) -> None:
    """Appends an element (given as lines with relative indentation) as the last child of `node`."""
    data = splicer.data
    indent = _line_indent(data, node.start)
    # The new child lines up with its last sibling when there is one (whatever the file's indentation style)
    last = _line_indent(data, node.children[-1].start) if node.children else ""
    inner = last if last and data[node.children[-1].start - len(last) - 1:node.children[-1].start - len(last)] == b"\n" \
        else indent + _unit(data, node)
    child = _block(lines, inner)
    if node.self_closing:
        start_tag = data[node.start:node.start_end - 2].rstrip().decode("utf-8")
        splicer.replace(node.start, node.end, f"{start_tag}>\n{inner}{child}\n{indent}</{node.tag}>")
    else:
        before_end = _line_indent(data, node.end_start)
        if before_end == indent and data[node.end_start - len(indent) - 1:node.end_start - len(indent)] == b"\n":
            splicer.insert(node.end_start - len(indent), f"{inner}{child}\n")
        else:
            splicer.insert(node.end_start, f"\n{inner}{child}\n{indent}")


def remove_node(splicer: Splicer, node: Node) -> None:
    data = splicer.data
    start = node.start
    while start > 0 and data[start - 1:start] in (b" ", b"\t", b"\n", b"\r"):
        start -= 1
    splicer.replace(start, node.end, b"")


def _indented(lines: list[str], unit: str, depth: int = 1) -> list[str]:
    return [unit * depth + line for line in lines]
