"""
The quiz kind's data: its simple Markdown source and the forgiving reader of its JSON (kinds/quiz.py draws the page).

  quiz.md       '# Title', a paragraph under it (the summary), then one step per '## ' heading:
                  a question   its choices as '- [ ] wrong' / '- [x] right' (several [x]: choose all that apply), an
                               explanation as '> ...' lines (shown after the answer)
                  a short answer   its accepted answers as '= ...' lines (any of them counts; case, accents and
                               extra spaces do not), an explanation as '> ...' lines
                  a matching   its pairs as '- left -> right' lines (two or more; the player matches them up), an
                               explanation as '> ...' lines
                  an ordering  its items in the right order as '1. first', '2. second' lines (two or more; the player
                               sees them shuffled and puts them in order), an explanation as '> ...' lines
                  a card       a heading with plain text under it (front = the heading, back = the text)
                and a line '- front :: back' anywhere makes a card too. A true / false question is a question with
                the two choices 'True' and 'False' (in the quiz's language). Under a question 'time: 30s' gives it a
                time limit (not a card). Before the first step: 'shuffle: questions' / 'answers' / 'both' (a new order
                at every attempt), 'time: 10m' (a limit for the whole quiz) and 'time: 20s each' (a limit for every
                question that has none of its own); durations as 45s, 10m, 1h, 1:30 or a number of seconds
  normalize(value)   {"title", "summary", "items": [{"type": "question", "text", "choices", "answer": [indices],
                     "explain"} | {"type": "short", "text", "accept": [answers], "explain"} | {"type": "match", "text",
                     "pairs": [[left, right]], "explain"} | {"type": "order", "text", "order": [items, right order],
                     "explain"} | {"type": "card", "front", "back"}]}, a question's "time" (seconds) when it has one,
                     and the quiz's "shuffle" ("questions" / "answers" / "both"), "time" (seconds for the whole quiz)
                     and "each" (seconds for every question) when set, from what a model writes: "questions" /
                     "cards" / "items" lists, "q" / "question", "options" / "choices", the answer as a choice's text, a
                     letter ("B"), a 0-based index or a list of them, choices as {"text", "correct": true}; a short
                     answer as {"type": "short" / "short_answer" / "text", "accept" / "answer": text or list}; a
                     matching as {"type": "match" / "matching", "pairs": [[l, r]] / [{"left", "right"}] / {l: r}};
                     an ordering as {"type": "order" / "ordering" / "sequence", "order" / "items" / "steps": list};
                     a time as 30, "30s", "10m" or "1:30"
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
MAX_TIME = 24 * 3600
SHUFFLES = ("questions", "answers", "both")
SHORT_TYPES = ("short", "short_answer", "short-answer", "shortanswer", "text", "fill", "open")
MATCH_TYPES = ("match", "matching", "pairs", "match_pairs")
ORDER_TYPES = ("order", "ordering", "sequence", "sort", "rank")
_CHOICE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s*\[([ xX✓✔])\]\s*(.+?)\s*$")
_PAIR = re.compile(r"^\s*(?:[-*+]\s+)?(.+?)\s+::\s+(.+?)\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_LETTER = re.compile(r"^[A-Ia-i]$")
_ACCEPT = re.compile(r"^\s*=\s+(.+?)\s*$")
_MATCH = re.compile(r"^\s*[-*+]\s+(.+?)\s+(?:->|→)\s+(.+?)\s*$")
_ORDER = re.compile(r"^\s*\d{1,2}[.)]\s+(?!\[)(.+?)\s*$")
_TIME = re.compile(r"^\s*time:\s*(.+?)\s*$", re.IGNORECASE)
_SHUFFLE = re.compile(r"^\s*shuffle:\s*(questions|answers|both|none)\s*$", re.IGNORECASE)
_DURATION = re.compile(r"^(\d{1,5}(?:\.\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hours?)?$", re.IGNORECASE)
_CLOCK = re.compile(r"^(\d{1,3}):([0-5]\d)$")
_EACH = re.compile(r"\s+(?:each|per question)$", re.IGNORECASE)


def _text(value, limit: int = MAX_TEXT) -> str:
    if value in (None, "") or isinstance(value, (dict, list)):
        return ""
    return " ".join(str(value).split())[:limit]


def seconds(value) -> int:
    """A duration as seconds (0 when none or not one): 30, "30s", "45 sec", "10m", "1h", "1:30"."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        found = int(value)
    else:
        text = str(value or "").strip().lower()
        clock, plain = _CLOCK.match(text), _DURATION.match(text)
        if clock:
            found = int(clock.group(1)) * 60 + int(clock.group(2))
        elif plain:
            unit = (plain.group(2) or "s")[0]
            found = int(float(plain.group(1)) * {"s": 1, "m": 60, "h": 3600}[unit])
        else:
            return 0
    return found if 0 < found <= MAX_TIME else 0


def duration(value: int) -> str:
    """Seconds as quiz.md writes them: 10m, 1h, 90s."""
    if value % 3600 == 0:
        return f"{value // 3600}h"
    return f"{value // 60}m" if value % 60 == 0 else f"{value}s"


def _timed(item: dict, raw: dict) -> dict:
    found = seconds(raw.get("time", raw.get("time_limit", raw.get("seconds"))))
    return dict(item, time=found) if found else item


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
    return _timed({"type": "question", "text": text, "choices": choices, "answer": answer or [0], "explain": explain},
                  raw)


def _short(raw: dict) -> dict | None:
    text = _text(raw.get("text", raw.get("question", raw.get("q"))))
    given = next((raw[name] for name in ("accept", "accepted", "answers", "answer") if raw.get(name) not in (None, "")),
                 [])
    accept = list(dict.fromkeys(found for found in (_text(one) for one in (given if isinstance(given, list) else [given]))
                                if found))[:MAX_ACCEPT]
    if not text or not accept:
        return None
    return _timed({"type": "short", "text": text, "accept": accept,
                   "explain": _text(raw.get("explain", raw.get("explanation", raw.get("why"))))}, raw)


def _pairs(given) -> list[list[str]]:
    if isinstance(given, dict):
        given = list(given.items())
    pairs = []
    for pair in given if isinstance(given, list) else []:
        if isinstance(pair, dict):
            pair = (pair.get("left", pair.get("term", pair.get("a"))), pair.get("right", pair.get("match", pair.get("b"))))
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            left, right = _text(pair[0]), _text(pair[1])
            if left and right and len(pairs) < MAX_CHOICES:
                pairs.append([left, right])
    return pairs


def _match(raw: dict) -> dict | None:
    text = _text(raw.get("text", raw.get("question", raw.get("q"))))
    pairs = _pairs(raw.get("pairs", raw.get("matches", raw.get("items"))))
    if not text or len(pairs) < 2:
        return None
    return _timed({"type": "match", "text": text, "pairs": pairs,
                   "explain": _text(raw.get("explain", raw.get("explanation", raw.get("why"))))}, raw)


def _order(raw: dict) -> dict | None:
    text = _text(raw.get("text", raw.get("question", raw.get("q"))))
    given = next((raw[name] for name in ("order", "items", "steps", "sequence", "choices") if isinstance(raw.get(name), list)),
                 [])
    order = [found for found in (_text(one) for one in given) if found][:MAX_CHOICES]
    if not text or len(order) < 2:
        return None
    return _timed({"type": "order", "text": text, "order": order,
                   "explain": _text(raw.get("explain", raw.get("explanation", raw.get("why"))))}, raw)


def _card(raw: dict) -> dict | None:
    front = _text(raw.get("front", raw.get("term", raw.get("q"))))
    back = _text(raw.get("back", raw.get("definition", raw.get("a", raw.get("answer")))))
    return {"type": "card", "front": front, "back": back} if front and back else None


def _item(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("type", "")).lower()
    if kind in MATCH_TYPES or (not kind and "pairs" in raw):
        return _match(raw)
    if kind in ORDER_TYPES or (not kind and "order" in raw and isinstance(raw.get("order"), list)):
        return _order(raw)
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
    data = {"title": _text(value.get("title"), MAX_TITLE), "summary": _text(value.get("summary", value.get("intro"))),
            "items": items}
    shuffle = str(value.get("shuffle") or "").strip().lower()
    if shuffle in SHUFFLES:
        data["shuffle"] = shuffle
    for key in ("time", "each"):
        found = seconds(value.get(key))
        if found:
            data[key] = found
    return data


def parse(markdown: str) -> dict:
    """quiz.md read into the data (module docstring); a step without a heading's text is skipped."""
    title, summary, items = "", [], []
    settings: dict = {}
    block: dict | None = None

    def close():
        if block is None:
            return
        explain = " ".join(block["explain"])
        timed = {"time": block["time"]} if block["time"] else {}
        if block["choices"]:
            items.append({"type": "question", "text": block["text"], "choices": block["choices"][:MAX_CHOICES],
                          "answer": block["answer"] or [0], "explain": explain, **timed})
        elif block["accept"]:
            items.append({"type": "short", "text": block["text"], "accept": block["accept"], "explain": explain,
                          **timed})
        elif len(block["pairs"]) >= 2 and not block["body"] and not block["order"]:
            items.append({"type": "match", "text": block["text"], "pairs": block["pairs"], "explain": explain, **timed})
        elif len(block["order"]) >= 2 and not block["body"] and not block["pairs"]:
            items.append({"type": "order", "text": block["text"], "order": block["order"], "explain": explain, **timed})
        elif block["raw"] or block["explain"]:
            items.append({"type": "card", "front": block["text"], "back": " ".join(block["raw"] + block["explain"])})

    for line in str(markdown or "").splitlines():
        heading = _HEADING.match(line)
        if heading and len(heading.group(1)) == 1 and not title and block is None:
            title = _text(heading.group(2), MAX_TITLE)
            continue
        if heading:
            close()
            block = {"text": _text(heading.group(2)), "choices": [], "answer": [], "explain": [], "body": [],
                     "accept": [], "pairs": [], "order": [], "raw": [], "time": 0}
            continue
        choice = _CHOICE.match(line)
        pair = None if choice else _PAIR.match(line)
        if pair:                                       # a card of its own: the step above ends here
            close()
            block = None
            items.append({"type": "card", "front": _text(pair.group(1)), "back": _text(pair.group(2))})
        elif block is None:
            setting, timing = _SHUFFLE.match(line), _TIME.match(line)
            if setting and not items:
                settings["shuffle"] = setting.group(1).lower()
            elif timing and not items and seconds(_EACH.sub("", timing.group(1))):
                settings["each" if _EACH.search(timing.group(1)) else "time"] = seconds(_EACH.sub("", timing.group(1)))
            elif line.strip() and not items:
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
            block["raw"].append(line.strip())
            match, order, timing = _MATCH.match(line), _ORDER.match(line), _TIME.match(line)
            if match:
                block["pairs"].append([_text(match.group(1)), _text(match.group(2))])
            elif order:
                block["order"].append(_text(order.group(1)))
            elif timing and seconds(timing.group(1)):
                block["time"] = seconds(timing.group(1))
            else:
                block["body"].append(line.strip())
    close()
    return normalize({"title": title, "summary": " ".join(summary), "items": items, **settings})


def to_markdown(data: dict) -> str:
    lines = [f"# {data['title']}"] if data.get("title") else []
    if data.get("summary"):
        lines += ["", data["summary"]]
    head = ([f"shuffle: {data['shuffle']}"] if data.get("shuffle") else []) + \
        ([f"time: {duration(data['time'])}"] if data.get("time") else []) + \
        ([f"time: {duration(data['each'])} each"] if data.get("each") else [])
    if head:
        lines += [""] + head
    for item in data.get("items", []):
        lines.append("")
        if item["type"] == "card":
            lines += [f"## {item['front']}", item["back"]]
            continue
        lines.append(f"## {item['text']}")
        if item["type"] == "short":
            lines += [f"= {answer}" for answer in item["accept"]]
        elif item["type"] == "match":
            lines += [f"- {left} -> {right}" for left, right in item["pairs"]]
        elif item["type"] == "order":
            lines += [f"{number}. {text}" for number, text in enumerate(item["order"], 1)]
        lines += [f"- [{'x' if index in item['answer'] else ' '}] {choice}" for index, choice in enumerate(item.get("choices", []))]
        if item.get("time"):
            lines.append(f"time: {duration(item['time'])}")
        if item.get("explain"):
            lines.append(f"> {item['explain']}")
    return "\n".join(lines).strip() + "\n"
