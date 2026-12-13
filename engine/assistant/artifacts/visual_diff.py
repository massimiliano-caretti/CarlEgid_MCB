"""
What changed between two versions, on the rendered page (docs/ARTIFACTS.md §7 "Compare versions"): the server reads
both pages (live_pages.entry_html), cuts each into its visible blocks and diffs them, then marks the blocks IN the
pages' own HTML, so the interface only shows them (artifact_visual_diff.js), with no script, in a sandboxed frame.

    compare(service, artifact_id, user, version, against)
        {version, against, kind, supported, reason, before, after, overlay, counts: {added, removed, changed},
         styles_changed, scripted}

  blocks    the elements a reader sees as one thing: a paragraph, a heading, a list item, a table row, a picture, a
            button, a field, an SVG shape; a container only when it holds text of its own (BLOCKS, a leaf rule).
            Each is signed by its tag, its own text and its attributes; difflib aligns the two lists of signatures
  marks     data-carlegid-diff="add" | "del" | "change" in the start tag of the block: `before` marks what went
            (del) and what changed, `after` what came (add) and what changed, `overlay` is `after` with the removed
            blocks put back as ghosts (del) where they were
  limits    kinds with a static page only (VISUAL_KINDS: a React component or a diagram is drawn by its scripts), at
            most MAX_BLOCKS blocks a page; styles_changed: the <style> / <link> of the head differ (no block shows it);
            scripted: a page with scripts, whose comparison shows its static markup only

The source diff (GET .../diff, the Code view's Changes) stays as it was.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from engine.assistant.artifacts.live_pages import entry_html, has_script
from engine.assistant.artifacts.members import VIEWER

VISUAL_KINDS = frozenset({"page", "document", "svg", "dashboard"})
MAX_BLOCKS = 4000
MAX_PAGE_CHARS = 1_000_000
MARK = "data-carlegid-diff"
VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
                  "track", "wbr"})
BLOCKS = frozenset({
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "blockquote", "pre", "tr", "caption", "figure",
    "figcaption", "img", "picture", "video", "audio", "canvas", "button", "input", "select", "textarea", "label",
    "summary", "hr", "div", "section", "article", "header", "footer", "nav", "aside", "main", "td", "th", "form",
    "fieldset", "legend", "details", "table", "ul", "ol", "dl", "a", "span", "strong", "em", "code",
    # SVG shapes
    "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "image", "use", "foreignobject",
})
INLINE = frozenset({"a", "span", "strong", "em", "code"})      # blocks only when they stand alone (no block parent)
SKIP = frozenset({"script", "style", "template", "noscript", "head", "title"})
SPACE = re.compile(r"\s+")
STYLE_PARTS = re.compile(r"<style\b[^>]*>.*?</style\s*>|<link\b[^>]*>", re.IGNORECASE | re.DOTALL)
HEAD = re.compile(r"<head\b[^>]*>(.*?)</head\s*>", re.IGNORECASE | re.DOTALL)


@dataclass
class Element:
    tag: str
    attrs: list[tuple[str, str | None]]
    start: int                    # offset of "<"
    tag_end: int                  # offset just after the start tag's ">"
    self_closing: bool
    parent: "Element | None"
    end: int = -1                 # offset after the end tag (or the start tag for a void element)
    own_text: list[str] = field(default_factory=list)
    text: list[str] = field(default_factory=list)
    block_children: int = 0
    skipped: bool = False

    def signature(self) -> str:
        words = " ".join(self.own_text if self.block_children else self.text)
        attrs = " ".join(f"{name}={value}" for name, value in sorted(self.attrs, key=lambda item: item[0])
                         if not name.startswith(MARK))
        return f"{self.tag}|{SPACE.sub(' ', words).strip()[:400]}|{attrs[:400]}"


class _Blocks(HTMLParser):
    """Every element with its offsets in the text (a forgiving parse: an end tag closes what is open above it)."""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.text = text
        self.lines = [0]
        for found in re.finditer("\n", text):
            self.lines.append(found.end())
        self.stack: list[Element] = []
        self.elements: list[Element] = []

    def _offset(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def _open(self, tag: str, attrs: list, self_closing: bool) -> None:
        start = self._offset()
        raw = self.get_starttag_text() or ""
        parent = self.stack[-1] if self.stack else None
        element = Element(tag, attrs, start, start + len(raw), self_closing, parent,
                          skipped=tag in SKIP or bool(parent and parent.skipped))
        self.elements.append(element)
        if self_closing or tag in VOID:
            element.end = element.tag_end
        else:
            self.stack.append(element)

    def handle_starttag(self, tag, attrs):
        self._open(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._open(tag, attrs, True)

    def handle_endtag(self, tag):
        if not any(element.tag == tag for element in self.stack):
            return
        start = self._offset()
        end = self.text.find(">", start)
        end = len(self.text) if end < 0 else end + 1
        while self.stack:
            element = self.stack.pop()
            element.end = end if element.tag == tag else start
            if element.tag == tag:
                break

    def handle_data(self, data):
        if not data.strip() or not self.stack or self.stack[-1].skipped:
            return
        self.stack[-1].own_text.append(data)
        for element in self.stack:
            element.text.append(data)

    def finish(self) -> list[Element]:
        self.feed(self.text)
        self.close()
        for element in self.stack:
            element.end = len(self.text)
        return self.elements


def blocks_of(html: str) -> list[Element]:
    """The page's visible blocks in document order (see the module doc)."""
    elements = _Blocks(html).finish()
    candidates = [element for element in elements if element.tag in BLOCKS and not element.skipped]
    marked = set(map(id, candidates))          # a link inside a paragraph is part of the paragraph
    candidates = [element for element in candidates if not (element.tag in INLINE and _has_block_parent(element, marked))]
    marked = set(map(id, candidates))
    for element in candidates:                   # how many candidate blocks each element holds
        parent = element.parent
        while parent is not None:
            if id(parent) in marked:
                parent.block_children += 1
            parent = parent.parent
    return [element for element in candidates if element.block_children == 0 or "".join(element.own_text).strip()]


def _has_block_parent(element: Element, marked: set) -> bool:
    parent = element.parent
    while parent is not None:
        if id(parent) in marked and parent.tag not in INLINE:
            return True
        parent = parent.parent
    return False


def _with_marks(html: str, marks: dict[int, str], inserts: dict[int, list[str]] | None = None) -> str:
    """The HTML with MARK="..." in the start tags at the given offsets (tag_end) and the ghost blocks inserted."""
    edits: list[tuple[int, str]] = [(at, f' {MARK}="{kind}"') for at, kind in marks.items()]
    edits += [(at, "".join(parts)) for at, parts in (inserts or {}).items()]
    out, last = [], 0
    for at, piece in sorted(edits, key=lambda item: item[0]):
        out.append(html[last:at])
        out.append(piece)
        last = at
    out.append(html[last:])
    return "".join(out)


def _mark_at(element: Element, html: str) -> int:
    """Where a mark goes in the start tag: before its ">" (or "/>")."""
    end = element.tag_end - 1
    return end - 1 if html[end - 1:end] == "/" else end


def _ghost(element: Element, html: str) -> str:
    outer = html[element.start:element.end if element.end > element.start else element.tag_end]
    at = _mark_at(element, html) - element.start
    return outer[:at] + f' {MARK}="del" aria-hidden="true"' + outer[at:]


def _styles(html: str) -> str:
    head = HEAD.search(html or "")
    return "".join(STYLE_PARTS.findall(head.group(1) if head else html or ""))


def diff_pages(before: str, after: str) -> dict[str, Any]:
    """The marked pages and the counts (see the module doc)."""
    old, new = blocks_of(before), blocks_of(after)
    if len(old) > MAX_BLOCKS or len(new) > MAX_BLOCKS:
        return {"supported": False, "reason": "size"}
    matcher = difflib.SequenceMatcher(None, [b.signature() for b in old], [b.signature() for b in new], autojunk=False)
    old_marks: dict[int, str] = {}
    new_marks: dict[int, str] = {}
    ghosts: dict[int, list[str]] = {}
    counts = {"added": 0, "removed": 0, "changed": 0}
    for operation, i1, i2, j1, j2 in matcher.get_opcodes():
        if operation == "equal":
            continue
        changed, removed, added = _pair(old[i1:i2], new[j1:j2])     # the same tag in order: changed
        for older, newer in changed:
            old_marks[_mark_at(older, before)] = new_marks[_mark_at(newer, after)] = "change"
        for element in removed:
            old_marks[_mark_at(element, before)] = "del"
        for element in added:
            new_marks[_mark_at(element, after)] = "add"
        counts["changed"] += len(changed)
        counts["removed"] += len(removed)
        counts["added"] += len(added)
        if removed:                                # the ghosts go where the removed blocks were
            place = _ghost_place(removed[0], new, j1, after)
            ghosts.setdefault(place, []).extend(_ghost(element, before) for element in _outermost(removed))
    return {"supported": True, "reason": "", "before": _with_marks(before, old_marks),
            "after": _with_marks(after, new_marks), "overlay": _with_marks(after, new_marks, ghosts),
            "counts": counts, "styles_changed": _styles(before) != _styles(after),
            "scripted": has_script(before) or has_script(after)}


def _pair(old: list[Element], new: list[Element]) -> tuple[list[tuple[Element, Element]], list[Element], list[Element]]:
    """(changed pairs, removed, added) of a replaced run: each older block takes the next newer one of its tag."""
    changed, removed, added, at = [], [], [], 0
    for older in old:
        match = next((index for index in range(at, len(new)) if new[index].tag == older.tag), None)
        if match is None:
            removed.append(older)
            continue
        added.extend(new[at:match])
        changed.append((older, new[match]))
        at = match + 1
    return changed, removed, added + new[at:]


def _ghost_place(removed: Element, new: list[Element], at: int, after: str) -> int:
    """Where removed blocks are put back in the newer page: after the block before them when it has the same kind
    of parent (a list item after a list item), else before the block that follows them, else at the body's end."""
    parent_tag = removed.parent.tag if removed.parent else ""
    previous = new[at - 1] if 0 < at <= len(new) else None
    if previous is not None and (previous.parent.tag if previous.parent else "") == parent_tag and previous.end > 0:
        return previous.end
    following = next((element for element in new[at:] if element.start >= (previous.end if previous else 0)), None)
    if following is not None:
        return following.start
    body_end = after.lower().rfind("</body")
    return body_end if body_end >= 0 else len(after)


def _outermost(elements: list[Element]) -> list[Element]:
    """The removed blocks not inside another removed block (a ghost is copied once)."""
    chosen = set(map(id, elements))
    found = []
    for element in elements:
        parent = element.parent
        while parent is not None and id(parent) not in chosen:
            parent = parent.parent
        if parent is None:
            found.append(element)
    return found


def compare(service: Any, artifact_id: str, user: Any, version: int, against: int | None = None) -> dict[str, Any]:
    record = service.get_as(artifact_id, user, VIEWER)
    older = int(against) if against is not None else int(version) - 1
    base = {"version": int(version), "against": older, "kind": record["kind"], "counts": {"added": 0, "removed": 0,
            "changed": 0}, "before": "", "after": "", "overlay": "", "styles_changed": False, "scripted": False}
    if record["kind"] not in VISUAL_KINDS:
        return {**base, "supported": False, "reason": "kind"}
    if older < 1 or older == int(version):
        return {**base, "supported": False, "reason": "version"}
    after, _, _ = entry_html(service, record, int(version))
    before, _, _ = entry_html(service, record, older)
    if not after or not before:
        return {**base, "supported": False, "reason": "page"}
    if len(after) > MAX_PAGE_CHARS or len(before) > MAX_PAGE_CHARS:
        return {**base, "supported": False, "reason": "size"}
    return {**base, **diff_pages(before, after)}


__all__ = ["MARK", "VISUAL_KINDS", "blocks_of", "compare", "diff_pages"]
