"""
The quiz kind's data: its simple Markdown source and the forgiving reader of its JSON (kinds/quiz.py draws the page).

  quiz.md       '# Title', a paragraph under it (the summary), then one step per '## ' heading:
                  a question   its choices as '- [ ] wrong' / '- [x] right' (several [x]: choose all that apply), an
                               explanation as '> ...' lines (shown after the answer)
                  a short answer   its accepted answers as '= ...' lines (any of them counts; case, accents and
                               extra spaces do not), an explanation as '> ...' lines
                  a card       a heading with plain text under it (front = the heading, back = the text)
                and a line '- front :: back' anywhere makes a card too. A true / false question is a question with
                the two choices 'True' and 'False' (in the quiz's language)
  normalize(value)   {"title", "summary", "items": [{"type": "question", "text", "choices", "answer": [indices],
                     "explain"} | {"type": "short", "text", "accept": [answers], "explain"} | {"type": "card", "front",
                     "back"}]} from what a model writes: "questions" /
                     "cards" / "items" lists, "q" / "question", "options" / "choices", the answer as a choice's text, a
                     letter ("B"), a 0-based index or a list of them, choices as {"text", "correct": true}; a short
                     answer as {"type": "short" / "short_answer" / "text", "accept" / "answer": text or list}
  parse(markdown)    the same from quiz.md
  to_markdown(data)  the data written back as quiz.md
"""

from __future__ import annotations

import re

MAX_ITEMS = 500
MAX_CHOICES = 9                      # the keys 1-9 pick a choice
MAX_TEXT = 2000
MAX_TITLE = 200
MAX_ACCEPT = 20
SHORT_TYPES = ("short", "short_answer", "short-answer", "shortanswer", "text", "fill", "open")
_CHOICE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s*\[([ xX✓✔])\]\s*(.+?)\s*$")
_PAIR = re.compile(r"^\s*(?:[-*+]\s+)?(.+?)\s+::\s+(.+?)\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_LETTER = re.compile(r"^[A-Ia-i]$")
_ACCEPT = re.compile(r"^\s*=\s+(.+?)\s*$")


def _text(value, limit: int = MAX_TEXT) -> str:
    if value in (None, "") or isinstance(value, (dict, list)):
        return ""
    return " ".join(str(value).split())[:limit]


def _indices(answer, choices: list[str]) -> list[int]:
    """The answer as choice indices: a choice's text, a letter, a 0-based index, or a list of them."""
    found: list[int] = []
    for one in answer if isinstance(answer, list) else [answer]:
        if isinstance(one, bool) or one is None:
            continue
        if isinstance(one, int) and 0 <= one < len(choices):
            found.append(one)
            continue
        text = _text(one, MAX_TEXT)
        lowered = [choice.lower() for choice in choices]
        if text.lower() in lowered:
            found.append(lowered.index(text.lower()))
        elif _LETTER.match(text) and ord(text.upper()) - 65 < len(choices):
            found.append(ord(text.upper()) - 65)
        elif text.isdigit() and 0 <= int(text) < len(choices):
            found.append(int(text))
    return sorted(set(found))


def _question(raw: dict) -> dict | None:
    text = _text(raw.get("text", raw.get("question", raw.get("q"))))
    given = raw.get("choices", raw.get("options", raw.get("answers")))
    choices, correct = [], []
    for choice in given if isinstance(given, list) else []:
        if isinstance(choice, dict):
            label = _text(choice.get("text", choice.get("label")))
            if label and choice.get("correct") is True:
                correct.append(len(choices))
        else:
            label = _text(choice)
        if label and len(choices) < MAX_CHOICES:
            choices.append(label)
    explain = _text(raw.get("explain", raw.get("explanation", raw.get("why"))))
    if not text:
        return None
    if not choices:                                   # a question with no choices is a card (its answer the back)
        back = _text(raw.get("answer", raw.get("back"))) or explain
        return {"type": "card", "front": text, "back": back} if back else None
    answer = sorted(set(correct + _indices(raw.get("answer", raw.get("correct")), choices)))
    return {"type": "question", "text": text, "choices": choices, "answer": answer or [0], "explain": explain}


def _short(raw: dict) -> dict | None:
    text = _text(raw.get("text", raw.get("question", raw.get("q"))))
    given = next((raw[name] for name in ("accept", "accepted", "answers", "answer") if raw.get(name) not in (None, "")),
                 [])
    accept = list(dict.fromkeys(found for found in (_text(one) for one in (given if isinstance(given, list) else [given]))
                                if found))[:MAX_ACCEPT]
    if not text or not accept:
        return None
    return {"type": "short", "text": text, "accept": accept,
            "explain": _text(raw.get("explain", raw.get("explanation", raw.get("why"))))}


def _card(raw: dict) -> dict | None:
    front = _text(raw.get("front", raw.get("term", raw.get("q"))))
    back = _text(raw.get("back", raw.get("definition", raw.get("a", raw.get("answer")))))
    return {"type": "card", "front": front, "back": back} if front and back else None


def _item(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("type", "")).lower()
    if kind in SHORT_TYPES or (kind != "question" and "accept" in raw and not raw.get("choices")):
        return _short(raw)
    if kind == "card" or ("front" in raw or "term" in raw) and kind != "question":
        return _card(raw)
    return _question(raw)


def normalize(value) -> dict:
    value = value if isinstance(value, dict) else {"items": value} if isinstance(value, list) else {}
    raw = []
    for key in ("items", "questions", "cards", "flashcards"):
        if isinstance(value.get(key), list):
            raw += [dict(item, type=item.get("type") or ("card" if key in ("cards", "flashcards") else ""))
                    if isinstance(item, dict) else item for item in value[key]]
    items = [found for found in map(_item, raw[:MAX_ITEMS * 2]) if found is not None][:MAX_ITEMS]
    return {"title": _text(value.get("title"), MAX_TITLE), "summary": _text(value.get("summary", value.get("intro"))),
            "items": items}


def parse(markdown: str) -> dict:
    """quiz.md read into the data (module docstring); a step without a heading's text is skipped."""
    title, summary, items = "", [], []
    block: dict | None = None

    def close():
        if block is None:
            return
        if block["choices"]:
            items.append({"type": "question", "text": block["text"], "choices": block["choices"][:MAX_CHOICES],
                          "answer": block["answer"] or [0], "explain": " ".join(block["explain"])})
        elif block["accept"]:
            items.append({"type": "short", "text": block["text"], "accept": block["accept"],
                          "explain": " ".join(block["explain"])})
        elif block["body"] or block["explain"]:
            items.append({"type": "card", "front": block["text"], "back": " ".join(block["body"] + block["explain"])})

    for line in str(markdown or "").splitlines():
        heading = _HEADING.match(line)
        if heading and len(heading.group(1)) == 1 and not title and block is None:
            title = _text(heading.group(2), MAX_TITLE)
            continue
        if heading:
            close()
            block = {"text": _text(heading.group(2)), "choices": [], "answer": [], "explain": [], "body": [],
                     "accept": []}
            continue
        choice = _CHOICE.match(line)
        pair = None if choice else _PAIR.match(line)
        if pair:                                       # a card of its own: the step above ends here
            close()
            block = None
            items.append({"type": "card", "front": _text(pair.group(1)), "back": _text(pair.group(2))})
        elif block is None:
            if line.strip() and not items:
                summary.append(line.strip())
        elif choice:
            if choice.group(1) != " ":
                block["answer"].append(len(block["choices"]))
            block["choices"].append(_text(choice.group(2)))
        elif _ACCEPT.match(line):
            block["accept"].append(_text(_ACCEPT.match(line).group(1)))
        elif line.lstrip().startswith(">"):
            block["explain"].append(line.lstrip()[1:].strip())
        elif line.strip():
            block["body"].append(line.strip())
    close()
    return normalize({"title": title, "summary": " ".join(summary), "items": items})


def to_markdown(data: dict) -> str:
    lines = [f"# {data['title']}"] if data.get("title") else []
    if data.get("summary"):
        lines += ["", data["summary"]]
    for item in data.get("items", []):
        lines.append("")
        if item["type"] == "card":
            lines += [f"## {item['front']}", item["back"]]
            continue
        lines.append(f"## {item['text']}")
        if item["type"] == "short":
            lines += [f"= {answer}" for answer in item["accept"]]
        lines += [f"- [{'x' if index in item['answer'] else ' '}] {choice}" for index, choice in enumerate(item.get("choices", []))]
        if item.get("explain"):
            lines.append(f"> {item['explain']}")
    return "\n".join(lines).strip() + "\n"
