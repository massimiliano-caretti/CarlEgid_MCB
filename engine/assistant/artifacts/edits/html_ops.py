"""
Ops on ONE element of a page's HTML or an SVG image (docs/ARTIFACTS.md §6 "Targeted edits"), addressed by a simple
CSS selector: `#id`, `tag`, `.class`, `tag.class#id`, `[attr=value]`, and descendants (`nav li.active`).

    text = apply(text, ops)        # Problem (one short line) when an op cannot be applied

  replace        the element's whole new HTML (its outer HTML)
  replace_inner  only what is between its tags
  add            text inside it at the end (where = end, the default) or the start (where = start), or before / after it
  delete         the element and what is inside it

The element must be unique (several matches: a Problem listing their lines) and written with its closing tag (or a
void / self-closing element). The spans come from Python's HTML parser (script and style bodies are not parsed as
tags), so the text around the element is never touched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

from engine.assistant.artifacts.edits.common import Problem, label, text_of

VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
                  "track", "wbr"})
INNER = ("replace_inner", "inner", "set_inner", "inner_html", "fill", "content")
POSITIONS = {"end": "end", "append": "end", "inside": "end", "last": "end", "bottom": "end",
             "start": "start", "prepend": "start", "first": "start", "top": "start",
             "before": "before", "above": "before", "after": "after", "below": "after"}
MAX_CANDIDATES = 6
COMPOUND = re.compile(r"""([a-zA-Z][\w-]*|\*)?((?:[#.][\w-]+|\[[^\]]+\])*)""")
PART = re.compile(r"""#([\w-]+)|\.([\w-]+)|\[\s*([\w:-]+)\s*(?:([~^$*|]?=)\s*["']?([^"'\]]*)["']?\s*)?\]""")


@dataclass
class Element:
    tag: str
    attrs: dict[str, str]
    start: int                       # "<" of its start tag
    open_end: int                    # just after its start tag
    close_start: int = -1            # "<" of its end tag (= open_end for a void element)
    end: int = -1                    # just after its end tag
    parent: int = -1                 # index of the parent element
    closed: bool = False             # its end tag (or void / self-closing) is in the text
    line: int = 0


class _Parser(HTMLParser):
    """The elements of a text with their character spans (getpos() turned into offsets)."""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.elements: list[Element] = []
        self.stack: list[int] = []
        self.starts = [0] + [index + 1 for index, char in enumerate(text) if char == "\n"]

    def _offset(self) -> int:
        line, column = self.getpos()
        return self.starts[line - 1] + column

    def _open(self, tag: str, attrs: list, empty: bool) -> None:
        start = self._offset()
        raw = self.get_starttag_text() or ""
        element = Element(tag.lower(), {key.lower(): value or "" for key, value in attrs}, start, start + len(raw),
                          parent=self.stack[-1] if self.stack else -1, line=self.getpos()[0])
        self.elements.append(element)
        if empty or element.tag in VOID:
            element.close_start, element.end, element.closed = element.open_end, element.open_end, True
        else:
            self.stack.append(len(self.elements) - 1)

    def handle_starttag(self, tag, attrs):
        self._open(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._open(tag, attrs, True)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if not any(self.elements[index].tag == tag for index in self.stack):
            return                                       # a stray end tag
        start = self._offset()
        close = self.text.find(">", start)
        while self.stack:
            element = self.elements[self.stack.pop()]
            if element.tag == tag:
                element.close_start, element.end, element.closed = start, (close + 1 if close >= 0 else len(self.text)), True
                return


def elements(text: str) -> list[Element]:
    parser = _Parser(text)
    parser.feed(text)
    parser.close()
    return parser.elements


def _compound(selector: str) -> tuple[str, list[tuple]] | None:
    found = COMPOUND.fullmatch(selector)
    if not found or not (found.group(1) or found.group(2)):
        return None
    return (found.group(1) or "*").lower(), [part.groups() for part in PART.finditer(found.group(2) or "")]


def _matches(element: Element, compound: tuple[str, list[tuple]]) -> bool:
    tag, parts = compound
    if tag != "*" and element.tag != tag:
        return False
    for ident, cls, name, operator, value in parts:
        if ident and element.attrs.get("id") != ident:
            return False
        if cls and cls not in element.attrs.get("class", "").split():
            return False
        if name:
            have = element.attrs.get(name.lower())
            if have is None or (operator and not _attr_ok(have, operator, value or "")):
                return False
    return True


def _attr_ok(have: str, operator: str, value: str) -> bool:
    return {"=": have == value, "~=": value in have.split(), "^=": have.startswith(value),
            "$=": have.endswith(value), "*=": value in have, "|=": have == value or have.startswith(value + "-")
            }.get(operator, False)


def select(found: list[Element], selector: str) -> list[int]:
    """Indexes of the elements matching `selector` (a bare word that names no tag: an id)."""
    words = selector.replace(">", " ").split()
    compounds = [_compound(word) for word in words]
    if not words or any(item is None for item in compounds):
        raise Problem(f"'{selector}' is not a selector this edit understands: use #id, tag, .class or tag[attr=value]")
    hits = [index for index, element in enumerate(found) if _matches(element, compounds[-1])
            and _ancestors_match(found, element.parent, compounds[:-1])]
    if not hits and len(words) == 1 and re.fullmatch(r"[\w-]+", words[0]):
        hits = [index for index, element in enumerate(found) if element.attrs.get("id") == words[0]]
    return hits


def _ancestors_match(found: list[Element], parent: int, compounds: list) -> bool:
    for compound in reversed(compounds):
        while parent >= 0 and not _matches(found[parent], compound):
            parent = found[parent].parent
        if parent < 0:
            return False
        parent = found[parent].parent
    return True


def _target(text: str, item: dict, head: str) -> Element:
    selector = str(item.get("at") or "").strip()
    if not selector:
        raise Problem(f"{head}: give at = the element (#id, tag, .class or tag[attr=value])")
    found = elements(text)
    hits = select(found, selector)
    if not hits:
        ids = [element.attrs["id"] for element in found if element.attrs.get("id")][:12]
        known = f" (the ids are: {', '.join(ids)})" if ids else ""
        raise Problem(f"{head}: no element matches '{selector}'{known}")
    if len(hits) > 1:
        lines = ", ".join(str(found[index].line) for index in hits[:MAX_CANDIDATES])
        raise Problem(f"{head}: '{selector}' matches {len(hits)} elements (lines {lines}): use its id or a more "
                      f"precise selector, or edits with its text")
    element = found[hits[0]]
    if not element.closed:
        raise Problem(f"{head}: the <{element.tag}> at line {element.line} has no closing tag: use edits with its text")
    return element


def _indent_at(text: str, offset: int) -> str | None:
    """The indentation before `offset` when only whitespace precedes it on its line, else None."""
    line_start = text.rfind("\n", 0, offset) + 1
    before = text[line_start:offset]
    return before if not before.strip() else None


def _indented(block: str, indent: str) -> str:
    """The block's lines after the first indented by `indent` (its first line goes where the element was), unless
    the block already carries the file's indentation (its last line starts with it)."""
    lines = block.strip("\n").split("\n")
    last = next((line for line in reversed(lines[1:]) if line.strip()), None)
    if last is None or (indent and last[:len(last) - len(last.lstrip())] == indent):
        return "\n".join(lines)
    return "\n".join(lines[:1] + [indent + line if line.strip() else line for line in lines[1:]])


def _position(item: dict) -> str:
    for key in ("where", "position", "place"):
        value = str(item.get(key) or "").strip().lower()
        if value in POSITIONS:
            return POSITIONS[value]
    if item.get("before") not in (None, "") and item.get("at") == item.get("before"):
        return "before"
    if item.get("after") not in (None, "") and item.get("at") == item.get("after"):
        return "after"
    return "end"


def _add(text: str, element: Element, block: str, where: str) -> str:
    indent = _indent_at(text, element.start)
    if where in ("before", "after"):
        piece = _indented(block, indent or "")
        if where == "before":
            at, piece = element.start, piece + ("\n" + indent if indent is not None else "")
        else:
            at, piece = element.end, ("\n" + indent if indent is not None else "") + piece
        return text[:at] + piece + text[at:]
    if element.end == element.open_end:
        raise Problem(f"<{element.tag}> holds nothing: add before or after it")
    inner = text[element.open_end:element.close_start]
    child = _child_indent(inner, indent)
    if where == "start":
        piece = _indented(block, child)
        if inner.startswith("\n"):
            piece = "\n" + child + piece
        return text[:element.open_end] + piece + text[element.open_end:]
    close_indent = _indent_at(text, element.close_start)
    if close_indent is not None and "\n" in inner:          # the end tag on its own line: a line before it
        line_start = text.rfind("\n", 0, element.close_start) + 1
        return text[:line_start] + child + _indented(block, child) + "\n" + text[line_start:]
    return text[:element.close_start] + _indented(block, child) + text[element.close_start:]


def _child_indent(inner: str, indent: str | None) -> str:
    lines = [line for line in inner.split("\n")[1:] if line.strip()]
    if lines:
        return lines[-1][:len(lines[-1]) - len(lines[-1].lstrip())]
    return (indent or "") + "  "


def _delete(text: str, element: Element) -> str:
    start, end = element.start, element.end
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end < 0 else line_end
    if not text[line_start:start].strip() and not text[end:line_end].strip():   # it fills its lines: they go too
        return text[:line_start] + text[min(line_end + 1, len(text)):]
    return text[:start] + text[end:]


def apply_one(text: str, item: dict, number: int) -> str:
    head = label(number, item)
    name = str(item.get("op") or "")
    element = _target(text, item, head)
    if name == "delete":
        return _delete(text, element)
    if name in ("replace", "set"):
        block = text_of(item, "the element's new HTML")
        indent = _indent_at(text, element.start)
        return text[:element.start] + _indented(block, indent or "") + text[element.end:]
    if name in INNER:
        if element.end == element.open_end:
            raise Problem(f"{head}: <{element.tag}> holds nothing: use replace")
        block = str(item.get("text") or "")
        return text[:element.open_end] + block + text[element.close_start:]
    if name == "add":
        return _add(text, element, text_of(item, "the HTML to add"), _position(item))
    raise Problem(f"{head}: unknown op; use replace, replace_inner, add or delete")


def apply(text: str, ops: list[dict]) -> str:
    """The text with every op applied in order (each one on the result of the one before)."""
    for number, item in enumerate(ops, 1):
        text = apply_one(text, item, item.get("_n") or number)
    return text


__all__ = ["Element", "apply", "elements", "select"]
