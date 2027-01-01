"""
The simple source of the tracker kind (kinds/tracker.py): a long list written as Markdown, the way a person (or a
small local model) writes it, read into the tracker's data, and written back for the md export.

  # Title                          the title (the first one only)
  a paragraph before any heading   the one-line summary
  ## Part / ### Phase / #### Section   the groups the items under them belong to
  *a line in italics*              a note under the heading above it (before any heading: under the summary)
  1. ⬜ ID — text                  an item: its number (written, else the next one), its mark, an optional id, the text
  - text / * text / + text         an item without a number
  - [ ] text / - [x] text          a checkbox item: to do / done
  - [waiting] text                 a status by name (a short word in brackets: a legend key or a new status)

The marks: ⬜ to do · ⚠️ to verify · ❓ waiting · 🚫 on hold · ✅ done (☐ ☑ ✔ too). An item without a mark has no
status. A paragraph line after an item continues that item. Tables, rules and other lines are left out.

  parse(text, skip=())   {title, summary, items: [{number, status, id, text, part, phase, section}], notes: [{at,
                         text}]}; `skip` leaves out the items of those statuses (the to-do page: done)
  to_markdown(data)      the data as such Markdown (parse(to_markdown(data)) gives the same items back)
  looks_like_id(text)    True for an item code like UNS-1, I213 A2, PI12 / PI13, TRK-2 (never ordinary words)
"""

from __future__ import annotations

import re

MARKS = {"⬜": "open", "☐": "open", "⚠️": "verify", "⚠": "verify", "❓": "waiting", "🚫": "hold", "✅": "done",
         "☑": "done", "☑️": "done", "✔": "done", "✔️": "done"}
_MARK = "|".join(sorted((re.escape(mark) for mark in MARKS), key=len, reverse=True))
_ITEM = re.compile(r"^\s{0,3}(?:(\d{1,6})[.)]|[-*+])\s+(.*)$")
_LEADING = re.compile(rf"^(?:({_MARK})\s*|\[([ xX])\]\s+|\[([a-z][\w-]{{0,23}})\]\s+(?!\())")
_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_NOTE = re.compile(r"^\s*(?:\*(?![\s*])(.+?)\*|_(?![\s_])(.+?)_)\s*$")
_ID_FIRST = re.compile(r"^#?(?:[A-Z][A-Z0-9]*[-./]?\d[\w.\-/]*|[A-Z]{2,}[\w.\-/]*|\d+[A-Za-z][\w.\-/]*)$")
_ID_TOKEN = re.compile(r"^(?:[A-Z0-9#(/][\w.\-/#()]*|[a-z]{1,3}|\([\w.]{1,6}\)|/)$")
_SEPARATORS = (" — ", " – ", " -- ")
MAX_ID = 40


def looks_like_id(text: str) -> bool:
    """An item code: a first token with capitals and digits (UNS-1, I213, F090, PI12, TRK-2, 3a), at most four
    tokens, none of them an ordinary lower-case word."""
    tokens = str(text or "").strip().strip("*").split()
    return (0 < len(tokens) <= 4 and len(" ".join(tokens)) <= MAX_ID and bool(_ID_FIRST.match(tokens[0]))
            and all(_ID_TOKEN.match(token) for token in tokens[1:]))


def split_id(rest: str) -> tuple[str, str]:
    """(id, text) of an item's words: "UNS-1 — Training page" -> ("UNS-1", "Training page"); no id: ("", rest)."""
    for separator in _SEPARATORS:
        head, found, body = rest.partition(separator)
        if found and looks_like_id(head):
            return head.strip().strip("*").strip(), body.strip()
    bold = re.match(r"^\*\*([^*]{1,40})\*\*\s*[:—–-]?\s+(.+)$", rest)
    if bold and looks_like_id(bold.group(1)):
        return bold.group(1).strip(), bold.group(2).strip()
    return "", rest.strip()


def _status(rest: str) -> tuple[str, str]:
    """(status, the words after it) of an item's text."""
    found = _LEADING.match(rest)
    if not found:
        return "", rest
    mark, box, word = found.groups()
    if mark:
        status = MARKS[mark]
    elif box is not None:
        status = "open" if box == " " else "done"
    else:
        status = word.lower()
    return status, rest[found.end():].lstrip()


def parse(text: str, skip: tuple[str, ...] = ()) -> dict:
    """The tracker's data read from Markdown (module docstring)."""
    title, summary, items, notes = "", [], [], []
    part = phase = section = ""
    heading_seen, last, number = False, None, 0
    for raw in str(text or "").replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            last = None
            continue
        heading = _HEADING.match(line)
        if heading:
            level, words = len(heading.group(1)), heading.group(2).strip()
            if level == 1 and not title and not heading_seen and not items:
                title = words
                continue
            heading_seen, last = True, None
            if level <= 2:
                part, phase, section = words, "", ""
            elif level == 3:
                phase, section = words, ""
            else:
                section = words
            continue
        note = _NOTE.match(line)
        if note:
            notes.append({"at": section or phase or part, "text": (note.group(1) or note.group(2)).strip()})
            last = None
            continue
        item = _ITEM.match(line)
        if item:
            written, rest = item.groups()
            status, rest = _status(rest.strip())
            ident, body = split_id(rest)
            number = int(written) if written else number + 1
            last = None
            if not body and not ident:
                continue
            if status in skip:
                continue
            last = {"number": number, "status": status, "id": ident, "text": body, "part": part, "phase": phase,
                    "section": section}
            items.append(last)
            continue
        if line.lstrip().startswith(("|", "<!--", "---", "***", "```", ">")):
            last = None
            continue
        if last is not None:                                      # a continuation line of the item above
            last["text"] = f"{last['text']} {line.strip()}".strip()
        elif not heading_seen and not items:
            summary.append(line.strip())
    return {"title": title, "summary": " ".join(summary), "items": items, "notes": notes}


_BACK = {"open": "⬜", "verify": "⚠️", "waiting": "❓", "hold": "🚫", "done": "✅"}


def to_markdown(data: dict) -> str:
    """The tracker's data as Markdown (the md export, and what a person edits by hand)."""
    lines = [f"# {data.get('title') or 'List'}", ""]
    if data.get("summary"):
        lines += [str(data["summary"]), ""]
    notes: dict[str, list[str]] = {}
    for note in data.get("notes") or []:
        notes.setdefault(note.get("at") or "", []).append(note.get("text") or "")
    lines += [f"*{text}*" for text in notes.pop("", [])]
    part = phase = section = None
    for item in data.get("items") or []:
        for level, key, current in ((2, "part", part), (3, "phase", phase), (4, "section", section)):
            value = item.get(key) or ""
            if value != current:
                if value:
                    lines += ["", f"{'#' * level} {value}", ""] + [f"*{text}*" for text in notes.pop(value, [])]
                if level == 2:
                    part, phase, section = value, None, None
                elif level == 3:
                    phase, section = value, None
                else:
                    section = value
        status = item.get("status") or ""
        mark = _BACK.get(status, f"[{status}]" if status else "")
        ident = f"{item['id']} — " if item.get("id") else ""
        lines.append(" ".join(word for word in (f"{item.get('number')}.", mark, f"{ident}{item.get('text') or ''}")
                              if word))
    return "\n".join(lines).strip() + "\n"
