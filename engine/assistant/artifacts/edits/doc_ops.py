"""
Edit operations of a document (index.md) by section, as the turn note numbers them.

A section is a heading line and its text up to the next heading of the same or a higher level (its sub-sections come
with it); the title heading (# at the top) holds only the introduction under it, up to the next heading of any level.
Section 0 is the text before the first heading, when there is any.

  outline(text)          "1. # Guida alle piante (intro, 2 paragraphs)", "2. ## Luce", ... numbered as the ops take
  view(text, limit, focus)  the outline, then the whole document (or, when it is longer than `limit`, the sections the
                         message names and the first lines of the others)
  apply(text, ops)       {"index.md": the new text} or Problem
    replace   at = the section (its number or its heading's words), text = its new Markdown; without a heading line
              the old heading is kept
    add       at = the section it comes AFTER (0 = at the top, under nothing; none = at the end), text = Markdown
    delete    at = the section
    rename    at = the section, text = the new heading words (its level kept)
    move      at = the section, to = the section it then follows (0 = first)
Several ops in one call name the sections as they were before the call.
"""

from __future__ import annotations

import difflib
import re

from engine.assistant.artifacts.edits.common import Problem, label, number, text_of

ENTRY = "index.md"
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


class Section:
    def __init__(self, level: int, heading: str, lines: list[str]):
        self.level, self.heading, self.lines = level, heading, lines

    @property
    def text(self) -> str:
        return "\n".join(self.lines).strip("\n")


def sections(text: str) -> list[Section]:
    """The document cut at every heading (outside code fences): flat, each heading with its own lines."""
    found: list[Section] = [Section(0, "", [])]
    fence = None
    for line in text.split("\n"):
        mark = _FENCE.match(line)
        if mark:
            fence = None if fence and mark.group(1)[0] == fence else (fence or mark.group(1)[0])
        heading = _HEADING.match(line) if fence is None and not mark else None
        if heading:
            found.append(Section(len(heading.group(1)), heading.group(2).strip(), [line]))
        else:
            found[-1].lines.append(line)
    if not found[0].text.strip():
        found.pop(0)
    return found


def _span(flat: list[Section], index: int) -> int:
    """The end (exclusive) of the section at `index` with its sub-sections; a level-1 title holds only its text."""
    level = flat[index].level
    if level <= 1:
        return index + 1
    end = index + 1
    while end < len(flat) and flat[end].level > level:
        end += 1
    return end


def _numbered(flat: list[Section]) -> list[tuple[int, Section]]:
    start = 0 if flat and flat[0].level == 0 else 1
    return [(start + offset, section) for offset, section in enumerate(flat)]


def outline(text: str) -> str:
    lines = []
    for n, section in _numbered(sections(text)):
        body = [line for line in section.lines[1 if section.level else 0:] if line.strip()]
        size = f" ({len(body)} lines)" if body else " (no text)"
        head = f"{'#' * section.level} {section.heading}" if section.level else "(text before the first heading)"
        lines.append(f"{n}. {head}{size}")
    return "\n".join(lines)


def view(text: str, limit: int = 6000, focus: str = "") -> str:
    head = "Sections:\n" + outline(text)
    if len(text) + len(head) <= limit:
        return f"{head}\nThe document:\n{text.strip()}"
    words = {word for word in re.findall(r"\w{4,}", focus.lower())}
    parts, used = [head, "The document (sections the message names in full, the others cut):"], len(head)
    for n, section in _numbered(sections(text)):
        named = section.heading and any(word in section.heading.lower() for word in words)
        block = section.text if named else "\n".join(section.lines[:3]) + ("\n[...]" if len(section.lines) > 3 else "")
        if used + len(block) > limit:
            parts.append(f"[sections from {n} on not shown: artifact_read]")
            break
        parts.append(block)
        used += len(block) + 1
    return "\n".join(parts)


def _find(flat: list[Section], value, item: dict, index: int) -> int:
    """The flat index of the section `value` names (its number, or words of its heading)."""
    numbered = _numbered(flat)
    if isinstance(value, (int, float)) or (isinstance(value, str) and re.fullmatch(r"\s*#?\d+\.?\s*", value)):
        n = number(value)
        found = next((at for at, (shown, _) in enumerate(numbered) if shown == n), None)
        if found is None:
            raise Problem(f"{label(index, item)}: there is no section {n} (1-{numbered[-1][0] if numbered else 0})")
        return found
    wanted = " ".join(re.sub(r"^#+\s*", "", str(value or "")).lower().split()).strip("«»\"' ")
    if not wanted:
        raise Problem(f"{label(index, item)}: give at = the section's number or heading")
    headings = [" ".join(section.heading.lower().split()) for section in flat]
    exact = [at for at, heading in enumerate(headings) if heading and heading == wanted]
    partial = exact or [at for at, heading in enumerate(headings) if heading and (wanted in heading or heading in wanted)]
    if len(partial) == 1:
        return partial[0]
    near = difflib.get_close_matches(wanted, [heading for heading in headings if heading], n=1, cutoff=0.6)
    if near and not partial:
        return headings.index(near[0])
    names = ", ".join(f'"{section.heading}"' for section in flat if section.heading)[:300]
    raise Problem(f"{label(index, item)}: {'several sections match' if partial else 'no section is'} "
                  f"{str(value)[:60]!r} (sections: {names})")


def _blocks(markdown: str, keep: Section | None) -> list[Section]:
    """The model's Markdown as sections; text without a heading under `keep`'s heading."""
    text = markdown.strip("\n")
    found = sections(text)
    if keep is not None and keep.level and (not found or found[0].level == 0):
        body = found[0].lines if found else []
        body = [""] + body if body and body[0].strip() else body       # a blank line under the heading
        found = [Section(keep.level, keep.heading, [keep.lines[0], *body])] + found[1:]
    return found


def apply(text: str, ops: list[dict]) -> dict[str, str]:
    flat = sections(text)
    slots: list[tuple[int | None, Section]] = list(enumerate(flat))

    def where(flat_index: int, item: dict, index: int) -> int:
        at = next((place for place, (orig, _) in enumerate(slots) if orig == flat_index), None)
        if at is None:
            raise Problem(f"{label(index, item)}: that section was removed in this call")
        return at

    def span(at: int) -> int:
        orig = slots[at][0]
        if orig is None:
            return at + 1
        last = _span(flat, orig)
        end = at + 1
        while end < len(slots) and (slots[end][0] is None or slots[end][0] < last):
            end += 1
        return end

    for index, item in enumerate(ops, 1):
        name = item.get("op")
        if name == "add":
            value = item.get("at")
            new = [(None, section) for section in _blocks(text_of(item, "the new section's Markdown"), None)]
            if value in (None, "", "end"):
                slots += new
            elif number(value) == 0 and not re.search(r"[A-Za-z]", str(value)):
                slots[0:0] = new
            else:
                at = where(_find(flat, value, item, index), item, index)
                end = span(at) if flat[slots[at][0]].level > 1 else at + 1
                slots[end:end] = new
        elif name in ("replace", "set", "delete", "rename", "move"):
            at = where(_find(flat, item.get("at"), item, index), item, index)
            end = span(at)
            section = slots[at][1]
            if name in ("replace", "set"):
                new = _blocks(text_of(item, "the section's new Markdown"), section)
                slots[at:end] = [(slots[at][0], new[0])] + [(None, block) for block in new[1:]] if new else []
            elif name == "delete":
                del slots[at:end]
            elif name == "rename":
                words = " ".join(re.sub(r"^#+\s*", "", text_of(item, "the new heading")).split())
                renamed = Section(section.level, words, [f"{'#' * section.level} {words}", *section.lines[1:]])
                slots[at] = (slots[at][0], renamed)
            else:
                moved = slots[at:end]
                del slots[at:end]
                target = item.get("to") if item.get("to") is not None else item.get("text")
                if number(target) == 0:
                    slots[0:0] = moved
                else:
                    place = where(_find(flat, target, item, index), item, index)
                    stop = span(place)
                    slots[stop:stop] = moved
        else:
            raise Problem(f"{label(index, item)}: a document takes replace, add, delete, rename, move (or edits for "
                          f"a few words)")
    out = "\n\n".join(section.text.strip("\n") for _, section in slots if section.text.strip())
    return {ENTRY: out.strip() + "\n"}
