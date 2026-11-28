"""
Edit operations of a deck (slides.md or slides.json, kinds/slides_model.py), numbered as the turn note shows them.

  view(source)             the deck as the model edits it: theme, then every slide "Slide 2 [two-column]" with its
                           Markdown (title, body, <!-- column -->, Notes:), cut to `limit` characters (the titles of
                           the slides left out stay listed)
  apply(source, ops)       {path: new text} or Problem
    add       at = the slide it comes AFTER (0 = first; none = at the end), text = its Markdown (several with ---)
    replace   at = n, text = the slide's new Markdown (a layout line <!-- layout: two-column --> changes its layout)
    delete    at = n (or "2,4")
    move      at = n, to = the position it takes (or after = the slide it then follows)
    theme     text = warm | dark | minimal | bold | academic (scuro, chiaro... too), accent = #rrggbb (optional)
    notes     at = n, text = the speaker notes
    layout    at = n, text = a layout name: the slide's text kept, its regions re-read ({"op": "two-column"} or a
              "layout" key: the same, or a replace in that layout when the op carries the slide's Markdown)
    rename    at = n, text = the new title
Numbers name the slides as they were BEFORE the call (the model numbers them from the note): a slide added after 3
and a move of 4 in one call both mean the deck it read.
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.edits.common import Problem, label, number, text_of
from engine.assistant.artifacts.kinds import slides_model as model

THEME_WORDS = {"scuro": "dark", "dark": "dark", "nero": "dark", "black": "dark", "night": "dark", "notte": "dark",
               "chiaro": "minimal", "light": "minimal", "bianco": "minimal", "white": "minimal", "minimale": "minimal",
               "minimal": "minimal", "caldo": "warm", "warm": "warm", "default": "warm", "audace": "bold",
               "bold": "bold", "vivace": "bold", "accademico": "academic", "academic": "academic",
               "formale": "academic", "formal": "academic"}


def entry(source: dict[str, str]) -> str:
    return model.JSON_ENTRY if model.JSON_ENTRY in source else model.MARKDOWN_ENTRY


def slide_markdown(slide: model.Slide) -> str:
    """One slide as the model reads and writes it: the layout line, its Markdown, its notes."""
    lines = [f"<!-- layout: {slide.layout} -->", model.body_markdown(slide)]
    if slide.notes:
        lines.append(f"Notes: {slide.notes}")
    return "\n".join(line for line in lines if line).strip()


def view(source: dict[str, str], limit: int = 6000) -> str:
    deck = model.read(source)
    head = f"Theme: {deck.theme}{f' (accent {deck.accent})' if deck.accent else ''}. {len(deck.slides)} slides:"
    parts, used, left_out = [head], len(head), []
    for index, slide in enumerate(deck.slides, 1):
        block = f"--- Slide {index} [{slide.layout}]\n{slide_markdown(slide)}"
        if used + len(block) > limit:
            left_out.append(f"{index}. {model.body_markdown(slide).splitlines()[0][:60] if model.body_markdown(slide) else ''}")
            continue
        parts.append(block)
        used += len(block) + 1
    if left_out:
        parts.append("Not shown (artifact_read for their text): " + "; ".join(left_out))
    return "\n".join(parts)


# the column markers a small model writes instead of <!-- column -->: "<!-- left column -->", "<!-- colonna destra -->"
_FIRST_COLUMN = re.compile(r"^\s*<!--\s*(?:(?:left|sinistra|first|prima)(?:\s+(?:column|colonna))?|(?:column|colonna)\s+"
                           r"(?:left|sinistra|1|uno))\s*:?\s*-->\s*$", re.I | re.M)
_SECOND_COLUMN = re.compile(r"^\s*<!--\s*(?:(?:right|destra|second|seconda)(?:\s+(?:column|colonna))?|(?:column|colonna)\s+"
                            r"(?:right|destra|2|due)|colonna)\s*:?\s*-->\s*$", re.I | re.M)


def _columns(text: str) -> str:
    """The model's column markers as slides.md writes them (the first one dropped, the second <!-- column -->)."""
    return _SECOND_COLUMN.sub("<!-- column -->", _FIRST_COLUMN.sub("", text))


def _parsed(markdown: str, forced_layout: str = "") -> list[model.Slide]:
    """Slides from the model's Markdown (read after a first slide, so no slide becomes a title slide by position)."""
    text = _columns(markdown.strip())
    if not forced_layout and "<!-- layout" not in text and re.search(r"^\s*<!--\s*column\s*-->\s*$", text, re.M):
        forced_layout = "two-column"                 # two columns written without the layout line
    if forced_layout and "<!-- layout" not in text:
        text = f"<!-- layout: {forced_layout} -->\n{text}"
    deck = model.read({model.MARKDOWN_ENTRY: "# _\n\n---\n\n" + text})
    return deck.slides[1:]


def _position(slots: list, original: int, item: dict, index: int, total: int) -> int:
    at = next((place for place, (orig, _) in enumerate(slots) if orig == original - 1), None)
    if at is None:
        raise Problem(f"{label(index, item)}: there is no slide {original} (the deck has {total}"
                      f"{'; it was deleted in this call' if 1 <= original <= total else ''})")
    return at


def _numbers(value, item: dict, index: int) -> list[int]:
    if str(value).strip().lower() in ("title", "cover", "copertina", "titolo", "first", "prima"):
        value = 1                                          # the title slide (the 9B model, 2026-11-16)
    found = [number(part) for part in str(value).replace(";", ",").split(",")] if value is not None else []
    found = [found_number for found_number in found if found_number is not None]
    if not found:
        raise Problem(f"{label(index, item)}: give at = the slide's number")
    return found


def apply(source: dict[str, str], ops: list[dict]) -> dict[str, str]:
    deck = model.read(source)
    total = len(deck.slides)
    slots: list[tuple[int | None, model.Slide]] = list(enumerate(deck.slides))
    for index, item in enumerate(ops, 1):
        name = item.get("op")
        layout = model.clean_layout(name) or (model.clean_layout(item.get("layout")) if item.get("layout") else "")
        if layout and name not in ("add", "replace", "set", "layout"):      # {"op": "two-column"} / {"layout": ...}
            name = "replace" if "#" in str(item.get("text") or "") or "\n" in str(item.get("text") or "") else "layout"
            item = {**item, "op": name, "text": item.get("text") if name == "replace" else layout}
        forced = layout if name in ("add", "replace", "set") else ""
        if name == "add":
            after = number(item.get("at")) if item.get("at") not in (None, "", "end") else total
            new = _parsed(text_of(item, "the new slide's Markdown"), forced)
            if not new:
                raise Problem(f"{label(index, item)}: the text holds no slide")
            if after is None or after <= 0:
                place = 0
            else:
                place = _position(slots, min(after, total), item, index, total) + 1
                while place < len(slots) and slots[place][0] is None:
                    place += 1                               # after the slides added there before, in order
            slots[place:place] = [(None, slide) for slide in new]
        elif name in ("replace", "set"):
            n = _numbers(item.get("at"), item, index)[0]
            at = _position(slots, n, item, index, total)
            new = _parsed(text_of(item, "the slide's new Markdown"), forced)
            if not new:
                raise Problem(f"{label(index, item)}: the text holds no slide")
            slots[at:at + 1] = [(slots[at][0], new[0])] + [(None, slide) for slide in new[1:]]
        elif name == "delete":
            for n in sorted(set(_numbers(item.get("at"), item, index)), reverse=True):
                slots.pop(_position(slots, n, item, index, total))
        elif name == "move":
            n = _numbers(item.get("at"), item, index)[0]
            after = number(item.get("after")) if item.get("after") is not None and item.get("at") != item.get("after") else None
            to = number(item.get("to") if item.get("to") is not None else item.get("text"))
            if to is None and after is None:
                raise Problem(f"{label(index, item)}: give to = the position slide {n} takes")
            if after is None and to == n:              # a move that moves nothing: the numbers were mixed up
                raise Problem(f"{label(index, item)}: slide {n} is already at position {to}; at = the slide to move, "
                              f"to = the position it takes (or after = the slide it then follows)")
            moved = slots.pop(_position(slots, n, item, index, total))
            if after is not None:                      # after = the slide it then follows (0 = first)
                place = 0 if after <= 0 else _position(slots, after, item, index, total) + 1
            else:
                place = max(0, min(len(slots), to - 1))
            slots.insert(place, moved)
        elif name == "theme":
            word = str(item.get("text") or item.get("theme") or "").strip().lower()
            theme = THEME_WORDS.get(word, word if word in model.THEMES else "")
            accent = model.clean_accent(item.get("accent") or (word if word.startswith("#") else ""))
            if not theme and not accent:
                raise Problem(f"{label(index, item)}: the themes are {', '.join(model.THEMES)} (or accent #rrggbb)")
            deck.theme = theme or deck.theme
            deck.accent = accent or deck.accent
        elif name in ("notes", "layout", "rename"):
            n = _numbers(item.get("at"), item, index)[0]
            at = _position(slots, n, item, index, total)
            slide = slots[at][1]
            if name == "notes":
                slide.notes = text_of(item, "the speaker notes").strip()
            elif name == "rename":
                slide.regions["title"] = " ".join(text_of(item, "the new title").split())
            else:
                layout = model.clean_layout(item.get("text"))
                if not layout:
                    raise Problem(f"{label(index, item)}: the layouts are {', '.join(model.LAYOUTS)}")
                again = _parsed(model.body_markdown(slide), layout)
                if again:
                    again[0].notes, again[0].align, again[0].size = slide.notes, slide.align, slide.size
                    slots[at] = (slots[at][0], again[0])
        else:
            raise Problem(f"{label(index, item)}: a deck takes add, replace, delete, move, theme, notes, layout, "
                          f"rename")
    deck.slides = [slide for _, slide in slots][:model.MAX_SLIDES]
    if not deck.slides:
        raise Problem("a deck keeps at least one slide")
    path = entry(source)
    if path == model.JSON_ENTRY:
        import json
        return {path: json.dumps(model.deck_json(deck), ensure_ascii=False, indent=2)}
    return {path: model.deck_markdown(deck)}


def _flat(text: str) -> str:
    text = re.sub(r"<!--\s*layout\s*:[^>]*-->", "", str(text or ""), flags=re.I)
    return " ".join(text.split())


def edits_as_ops(source: dict[str, str], edits) -> list[dict] | None:
    """`edits` whose old text is a slide AS THE NOTE SHOWS IT (with its layout line) turned into replace ops: the model
    copies the view, not slides.md. None when one of them names no slide."""
    if not isinstance(edits, list) or not edits:
        return None
    slides = [_flat(model.body_markdown(slide)) for slide in model.read(source).slides]
    found = []
    for edit in edits:
        old = _flat(edit.get("old") if isinstance(edit, dict) else "")
        if not old or not isinstance(edit.get("new"), str):
            return None
        at = next((n for n, text in enumerate(slides, 1) if text == old), None) or next(
            (n for n, text in enumerate(slides, 1) if old in text or (len(text) > 10 and text in old)), None)
        if at is None:
            return None
        found.append({"op": "replace", "at": at, "text": edit["new"], "_n": len(found) + 1})
    return found
