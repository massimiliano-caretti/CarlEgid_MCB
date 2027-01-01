"""
S-expressions of KiCad 6+ files (.kicad_sch, .kicad_pcb, .kicad_sym, .kicad_mod; also the KiCad 4-5 .kicad_pcb):
a located tree for reading and for byte-preserving edits.

Every list node keeps the byte offsets of its brackets in the source, and every atom the offsets of its token, so an
edit replaces exactly one range of the original bytes (a property's value, an `(at ...)` node) and leaves everything
else untouched (formatting, comments in strings, unknown future tokens). The parser is bounded (file size, number of
tokens, nesting depth) because the files are untrusted; nothing in them is ever executed.

Atoms: a quoted string keeps `quoted=True` (its text unescaped), a bare symbol or number is kept as written.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

MAX_TOKENS = 8_000_000            # about 60-100 MB of KiCad text: the reader's ceiling for one file
MAX_DEPTH = 200                   # KiCad files nest about 10 deep; anything deeper is refused


class SexprError(ValueError):
    """The text is not a well-formed S-expression (the message says where)."""


@dataclass
class Atom:
    text: str
    quoted: bool
    start: int
    end: int

    def __str__(self) -> str:
        return self.text


@dataclass
class Node:
    """A bracketed list: items[0] is normally the head symbol (`symbol`, `property`, `at`...)."""
    items: list = field(default_factory=list)
    start: int = 0                # offset of "("
    end: int = 0                  # offset just after ")"

    @property
    def head(self) -> str:
        return self.items[0].text if self.items and isinstance(self.items[0], Atom) else ""

    def children(self, head: str | None = None) -> list["Node"]:
        return [item for item in self.items if isinstance(item, Node) and (head is None or item.head == head)]

    def child(self, head: str) -> "Node | None":
        return next((item for item in self.items if isinstance(item, Node) and item.head == head), None)

    def atoms(self) -> list[str]:
        """The atoms after the head, as text."""
        return [item.text for item in self.items[1:] if isinstance(item, Atom)]

    def atom(self, index: int, default: str = "") -> str:
        values = self.atoms()
        return values[index] if index < len(values) else default

    def value(self, head: str, default: str = "") -> str:
        """The first atom of the child `(head value)`."""
        node = self.child(head)
        return node.atom(0, default) if node is not None else default

    def numbers(self, head: str) -> list[float]:
        node = self.child(head)
        return finite_numbers(node.atoms()) if node is not None else []

    def has_flag(self, flag: str) -> bool:
        """A bare atom (`hide`, `locked`) or a `(flag yes)` child (KiCad 9 style)."""
        if any(isinstance(item, Atom) and not item.quoted and item.text == flag for item in self.items[1:]):
            return True
        node = self.child(flag)
        return node is not None and node.atom(0, "yes") in ("yes", "true")

    def walk(self):
        """Every node below (depth first, this one included)."""
        stack = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node.children()))


def finite_numbers(values: list[str]) -> list[float]:
    """The leading numbers of a list of atoms (stops at the first that is not a finite number: "inf" and "nan"
    would break every computation made with the coordinates)."""
    numbers = []
    for value in values:
        try:
            number = float(value)
        except ValueError:
            break
        if not math.isfinite(number):
            break
        numbers.append(number)
    return numbers


def _is_space(char: str) -> bool:
    return char in " \t\r\n\f\v"


def parse(text: str, max_tokens: int = MAX_TOKENS) -> Node:
    """
    The single top-level list of `text` (KiCad files have exactly one). Offsets are character offsets of `text`;
    files are read as UTF-8 so they map to bytes through encode() only where an edit needs it (writer.py splices the
    decoded text and re-encodes the whole file, which is byte-identical outside the edited ranges).
    """
    stack: list[Node] = []
    root: Node | None = None
    position, length, tokens = 0, len(text), 0
    while position < length:
        char = text[position]
        if _is_space(char):
            position += 1
            continue
        tokens += 1
        if tokens > max_tokens:
            raise SexprError(f"more than {max_tokens:,} tokens: too large to read")
        if char == "(":
            if root is not None and not stack:
                raise SexprError(f"text after the end of the expression at offset {position}")
            if len(stack) >= MAX_DEPTH:
                raise SexprError(f"nested more than {MAX_DEPTH} levels deep at offset {position}")
            node = Node(start=position)
            if stack:
                stack[-1].items.append(node)
            else:
                root = node
            stack.append(node)
            position += 1
        elif char == ")":
            if not stack:
                raise SexprError(f"unbalanced ')' at offset {position}")
            node = stack.pop()
            node.end = position + 1
            position += 1
        elif char == '"':
            start = position
            position += 1
            chunks = []
            while True:
                if position >= length:
                    raise SexprError(f"string not closed (opened at offset {start})")
                char = text[position]
                if char == "\\" and position + 1 < length:
                    following = text[position + 1]
                    chunks.append({"n": "\n", "t": "\t", "r": "\r"}.get(following, following))
                    position += 2
                    continue
                if char == '"':
                    position += 1
                    break
                chunks.append(char)
                position += 1
            if not stack:
                raise SexprError(f"string outside the expression at offset {start}")
            stack[-1].items.append(Atom("".join(chunks), True, start, position))
        else:
            start = position
            while position < length and not _is_space(text[position]) and text[position] not in '()"':
                position += 1
            if not stack:
                raise SexprError(f"text outside the expression at offset {start}")
            stack[-1].items.append(Atom(text[start:position], False, start, position))
    if stack:
        raise SexprError("the expression is not closed (missing ')' at the end: truncated file?)")
    if root is None:
        raise SexprError("no S-expression in the file")
    return root


# --------------------------------------------------------------------------- #
# Writing new nodes
# --------------------------------------------------------------------------- #

def quote(text: str) -> str:
    """A KiCad quoted string."""
    escaped = str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def number(value: float) -> str:
    """KiCad's number style: up to 4 decimals (schematic) / 6 (board), no trailing zeros, no exponent."""
    if not math.isfinite(float(value)):
        raise SexprError(f"{value} is not a number KiCad can store")    # never "inf" / "nan" in a file
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


class Raw(str):
    """Text written as is (a symbol or a number), not quoted."""


def dumps(value, indent: int = 0, step: str = "  ") -> str:
    """
    A nested Python value as KiCad text: tuples/lists are lists, Raw and numbers are bare, other strings quoted.
    Short lists stay on one line, long ones put their sub-lists on their own lines (like KiCad's own formatter).
    """
    if isinstance(value, Raw):
        return str(value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return number(value)
    if isinstance(value, str):
        return quote(value)
    parts = list(value)
    flat = [dumps(item, 0, step) for item in parts]
    one_line = "(" + " ".join(flat) + ")"
    nested = any(isinstance(item, (list, tuple)) for item in parts)
    if len(one_line) <= 100 and "\n" not in one_line and not (nested and len(parts) > 4):
        return one_line
    pad = step * (indent + 1)
    split = next((n for n, item in enumerate(parts) if isinstance(item, (list, tuple))), len(parts))
    head = [dumps(item, indent + 1, step) for item in parts[:split]]
    body = [pad + dumps(item, indent + 1, step) for item in parts[split:]]     # the order is kept
    return "(" + " ".join(head) + "\n" + "\n".join(body) + "\n" + step * indent + ")"


def source_of(text: str, node: Node | Atom) -> str:
    """The original text of a node or atom."""
    return text[node.start:node.end]
