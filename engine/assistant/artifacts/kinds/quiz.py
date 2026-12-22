"""
The quiz kind ("Quiz"): questions to answer and flashcards to flip, one at a time, scored, with the keyboard.

  quiz.json     {"title", "summary", "items": [{"type": "question", "text", "choices", "answer", "explain"} |
                {"type": "card", "front", "back"}]}; "questions" / "cards" lists and a model's other spellings are read
                too (quiz_text.normalize)
  quiz.md       the simple source (quiz_text.parse): '## Question?' with '- [ ] wrong' / '- [x] right' and '> why';
                '## Question?' with '= accepted answer' lines (a short answer, typed); '## Question?' with
                '- left -> right' lines (a matching) or '1. first' lines (an ordering, written in the right order);
                '## Front' with the back as text under it; '- front :: back'; 'time: 30s' under a question,
                'shuffle: both', 'time: 10m' and 'time: 20s each' before the first step. Markdown written as the content of
                quiz.json is kept as quiz.md; a valid quiz.json wins over a quiz.md
  render        {"index.html": the page, the sources kept}: every step is drawn here, escaped, and reads without the
                script (the answers folded in <details>); assets/quiz.js shows one step at a time with a progress
                bar, checks the choices (1-9, Enter), flips a card (Space) and asks whether it was known (1 / 2), moves
                with the arrows, gives the score and the mistakes to review at the end, and keeps the progress in the
                artifact's per-viewer storage (the "storage" capability, declared by the kind; in memory elsewhere).
                A matching is answered by dragging the answers onto the items or choosing them in the lists, an
                ordering by dragging the items or moving them (their buttons, Alt + arrows); both are drawn here in a
                fixed scrambled order and shuffled again by the script at every attempt, as the questions and the
                choices are when the quiz asks for it. A time limit (the whole quiz, each question) shows a
                countdown; at zero the step is locked and counted as unanswered (the whole quiz: the results).
                Their code, styles and labels (assets/quiz_parts.*, quiz_timer.*) ride only on a quiz that uses them
  editor        for the owner or an editor only (kinds/edit_kit.py, assets/quiz_edit.js): add, edit, reorder and
                delete questions (one or several right answers, true / false, short answer) and cards, with the
                explanation and a live preview; saved as quiz.md (quiz.json when a text would not read back from
                Markdown)
  EXPORTS       html (the page), json (the cleaned data), md (quiz.md)
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Files, Kind, Source, asset, kept_sources, size_problems,
                                                   text_export, text_of)
from engine.assistant.artifacts.kinds.quiz_text import normalize, parse, to_markdown
from engine.core.i18n import mark

ENTRY = "quiz.json"
SIMPLE = "quiz.md"
CAPABILITIES = {"storage": True}
TIMED = mark("This quiz is timed: the time runs from Start and cannot be paused.")
LABELS = (
    mark("Quiz"), mark("Question {n} of {total}"), mark("Card {n} of {total}"), mark("Choose one answer"),
    mark("Choose all that apply"), mark("Check"), mark("Next"), mark("Previous"), mark("Show the answer"),
    mark("That's right"), mark("Not quite"), mark("The answer"), mark("Did you know it?"), mark("Not yet"),
    mark("I knew it"), mark("Your score"), mark("{right} of {total}"), mark("Review your mistakes"),
    mark("Start again"), mark("Nothing to review: all correct."), mark("Keys"), mark("choose"), mark("check / next"),
    mark("flip"), mark("previous / next"), mark("Progress saved"), mark("This quiz has no questions yet."), mark("See the results"),
    mark("Type your answer"), mark("Your answer"), mark("Progress"),
)
# only on a page that has them (a matching, an ordering, a time limit): a quiz without them stays as light as before
MATCH_LABELS = (mark("Match each item with its pair"), mark("Choose a match"))
ORDER_LABELS = (mark("Put these in order"), mark("Move up"), mark("Move down"), mark("move an item"))
TIMER_LABELS = (mark("Time remaining"), mark("Time is up"), mark("{n} seconds left"), mark("{n} minutes left"),
                mark("Start"), TIMED)
# the editor's labels (assets/quiz_edit.js)
EDIT_LABELS = (
    mark("Summary"), mark("Add a question"), mark("Add a flashcard"), mark("Question type"), mark("One right answer"),
    mark("Several right answers"), mark("True or false"), mark("Short answer"), mark("Flashcard"),
    mark("Question text"), mark("Choice {n}"), mark("Right answer"), mark("Add a choice"), mark("Remove the choice"),
    mark("True"), mark("False"), mark("Accepted answer"), mark("Add an accepted answer"),
    mark("Explanation (shown after the answer)"), mark("Front of the card"), mark("Back of the card"),
    mark("Write the question"), mark("Add at least two choices"), mark("Mark the right answer"),
    mark("Write both sides of the card"), mark("Add at least one accepted answer"),
    mark("Not saved until it is complete"), mark("Try it: choose an answer"), mark("Click the card to flip it"),
    mark("Case, accents and extra spaces do not count."), mark("Question {n} of {total}"), mark("Card {n} of {total}"),
    mark("Check"), mark("That's right"), mark("Not quite"), mark("The answer"), mark("Choose one answer"),
    mark("Choose all that apply"), mark("Type your answer"), mark("Your answer"),
    mark("This quiz has no questions yet."), mark("Matching"), mark("Ordering"), mark("Item"), mark("Its match"),
    mark("Add a pair"), mark("Remove the pair"), mark("Add an item"), mark("Remove the item"),
    mark("Add at least two pairs"), mark("Add at least two items"),
    mark("Write the items in the right order: each player gets them shuffled."), mark("Match each item with its pair"),
    mark("Put these in order"), mark("Shuffle"), mark("Do not shuffle"), mark("The questions"), mark("The answers"),
    mark("The questions and the answers"), mark("Time for the whole quiz (minutes)"),
    mark("Time for each question (seconds)"), mark("Time limit (seconds)"), mark("No limit"),
)
EDIT_SCRIPTS = ("quiz_text.js", "quiz_edit.js")
EDIT_STYLES = ("quiz_parts.css", "quiz_edit.css")   # the preview draws matchings and orderings


def _t(label: str, **params) -> str:
    """A label the page translates: data-t holds the English, the params ride as data-* attributes."""
    shown = label.format(**params) if params else label
    extra = "".join(f' data-{name}="{escape(str(value))}"' for name, value in params.items())
    return f'<span data-t="{escape(label)}"{extra}>{escape(shown)}</span>'


def read(source: Source) -> tuple[dict, str, list[str]]:
    """(the data, "md" when it was read from Markdown else "json", problems that stop it)."""
    text = text_of(source, ENTRY)
    if ENTRY in source and text.strip() and lenient.looks_like_json(text):
        value, problems = lenient.loads(text, ENTRY)
        return normalize(value), "json", problems
    path = ENTRY if ENTRY in source and text.strip() else SIMPLE
    if path not in source:
        return normalize({}), "json", [f"a quiz needs {ENTRY} or {SIMPLE} ('## Question?' then '- [ ] wrong', "
                                       "'- [x] right'; '## Front' then the back as text)"]
    markdown = lenient.strip_fences(text_of(source, path))
    data = parse(markdown)
    problems = [] if data["items"] or not markdown.strip() else [
        f"{path}: no question or card found ('## Question?' with '- [x] right' / '- [ ] wrong' lines, or "
        "'- front :: back')"]
    return data, "md", problems


def load(source: Source) -> dict:
    return read(source)[0]


def _question(item: dict, number: int, total: int) -> str:
    many = len(item["answer"]) > 1
    choices = "".join(
        f'<li><button type="button" class="qz-choice" data-i="{index}" aria-pressed="false">'
        f'<kbd aria-hidden="true">{index + 1}</kbd><span>{escape(choice)}</span></button></li>'
        for index, choice in enumerate(item["choices"]))
    right = "; ".join(escape(item["choices"][index]) for index in item["answer"] if index < len(item["choices"]))
    explain = f'<p class="qz-why">{escape(item["explain"])}</p>' if item["explain"] else ""
    return (f'<li class="qz-step qz-q" id="step-{number}" data-answer="{",".join(map(str, item["answer"]))}"'
            f'{" data-many" if many else ""}{_timed(item)} aria-labelledby="qz-h{number}">'
            f'<p class="qz-kicker">{_t("Question {n} of {total}", n=number, total=total)}</p>'
            f'<h2 id="qz-h{number}">{escape(item["text"])}</h2>'
            f'<p class="qz-how">{_t("Choose all that apply" if many else "Choose one answer")}</p>'
            f'<ol class="qz-choices" role="group" aria-labelledby="qz-h{number}">{choices}</ol>'
            f'<div class="qz-result" aria-live="polite"></div>'
            f'<details class="qz-fallback"><summary>{_t("Show the answer")}</summary><p><strong>{right}</strong></p>'
            f'{explain}</details>'
            f'<div class="qz-explain" hidden><p class="qz-right">{_t("The answer")}: <strong>{right}</strong></p>'
            f'{explain}</div></li>')


def _short(item: dict, number: int, total: int) -> str:
    accept = escape(json.dumps(item["accept"], ensure_ascii=False))
    right = "; ".join(escape(answer) for answer in item["accept"])
    explain = f'<p class="qz-why">{escape(item["explain"])}</p>' if item["explain"] else ""
    return (f'<li class="qz-step qz-q qz-short" id="step-{number}" data-accept="{accept}"{_timed(item)} '
            f'aria-labelledby="qz-h{number}">'
            f'<p class="qz-kicker">{_t("Question {n} of {total}", n=number, total=total)}</p>'
            f'<h2 id="qz-h{number}">{escape(item["text"])}</h2>'
            f'<p class="qz-how">{_t("Type your answer")}</p>'
            f'<input class="qz-input" type="text" autocomplete="off" spellcheck="false" aria-labelledby="qz-h{number}" '
            f'data-t-placeholder="Your answer" placeholder="Your answer">'
            f'<div class="qz-result" aria-live="polite"></div>'
            f'<details class="qz-fallback"><summary>{_t("Show the answer")}</summary><p><strong>{right}</strong></p>'
            f'{explain}</details>'
            f'<div class="qz-explain" hidden><p class="qz-right">{_t("The answer")}: <strong>{right}</strong></p>'
            f'{explain}</div></li>')


def scrambled(count: int, key: str) -> list[int]:
    """0..count-1 in a fixed order that is not the right one (the page without its script, which shuffles again)."""
    order = sorted(range(count), key=lambda index: hashlib.sha256(f"{key}\x00{index}".encode("utf-8")).hexdigest())
    return order[1:] + order[:1] if count > 1 and order == list(range(count)) else order


def _timed(item: dict) -> str:
    return f' data-time="{item["time"]}"' if item.get("time") else ""


def _folded(right: str, explain: str) -> str:
    return (f'<div class="qz-result" aria-live="polite"></div>'
            f'<details class="qz-fallback"><summary>{_t("Show the answer")}</summary><p><strong>{right}</strong></p>'
            f'{explain}</details>'
            f'<div class="qz-explain" hidden><p class="qz-right">{_t("The answer")}: <strong>{right}</strong></p>'
            f'{explain}</div>')


def _match(item: dict, number: int, total: int) -> str:
    pairs = item["pairs"]
    options = "".join(f'<option value="{index}">{escape(pairs[index][1])}</option>'
                      for index in scrambled(len(pairs), item["text"]))
    rows = "".join(
        f'<li class="qz-pair" data-i="{index}"><span class="qz-left" id="qz-l{number}-{index}">{escape(left)}</span>'
        f'<select class="qz-pick" aria-labelledby="qz-l{number}-{index}"><option value="" data-t="Choose a match">'
        f'Choose a match</option>{options}</select></li>' for index, (left, _) in enumerate(pairs))
    right = "; ".join(f"{escape(left)} → {escape(other)}" for left, other in pairs)
    explain = f'<p class="qz-why">{escape(item["explain"])}</p>' if item["explain"] else ""
    return (f'<li class="qz-step qz-q qz-match" id="step-{number}"{_timed(item)} aria-labelledby="qz-h{number}">'
            f'<p class="qz-kicker">{_t("Question {n} of {total}", n=number, total=total)}</p>'
            f'<h2 id="qz-h{number}">{escape(item["text"])}</h2>'
            f'<p class="qz-how">{_t("Match each item with its pair")}</p>'
            f'<ol class="qz-pairs">{rows}</ol><div class="qz-bank" aria-hidden="true"></div>'
            + _folded(right, explain) + '</li>')


def _order(item: dict, number: int, total: int) -> str:
    move = ('<button type="button" class="qz-move" data-by="{0}" data-t-label="{1}" aria-label="{1}" '
            'data-t-title="{1}" title="{1}">{2}</button>')
    rows = "".join(
        f'<li class="qz-item" data-i="{index}" tabindex="0"><span class="qz-grip" aria-hidden="true"></span>'
        f'<span class="qz-label">{escape(item["order"][index])}</span>'
        f'{move.format(-1, "Move up", "↑")}{move.format(1, "Move down", "↓")}</li>'
        for index in scrambled(len(item["order"]), item["text"]))
    right = "; ".join(f"{index}. {escape(text)}" for index, text in enumerate(item["order"], 1))
    explain = f'<p class="qz-why">{escape(item["explain"])}</p>' if item["explain"] else ""
    return (f'<li class="qz-step qz-q qz-order" id="step-{number}"{_timed(item)} aria-labelledby="qz-h{number}">'
            f'<p class="qz-kicker">{_t("Question {n} of {total}", n=number, total=total)}</p>'
            f'<h2 id="qz-h{number}">{escape(item["text"])}</h2>'
            f'<p class="qz-how">{_t("Put these in order")}</p>'
            f'<ol class="qz-items" aria-labelledby="qz-h{number}">{rows}</ol>' + _folded(right, explain) + '</li>')


def _card(item: dict, number: int, total: int) -> str:
    return (f'<li class="qz-step qz-card" id="step-{number}" aria-labelledby="qz-h{number}">'
            f'<p class="qz-kicker">{_t("Card {n} of {total}", n=number, total=total)}</p>'
            f'<div class="qz-face" tabindex="0" role="button" aria-pressed="false">'
            f'<h2 id="qz-h{number}" class="qz-front">{escape(item["front"])}</h2>'
            f'<p class="qz-back">{escape(item["back"])}</p></div>'
            f'<details class="qz-fallback"><summary>{_t("Show the answer")}</summary><p>{escape(item["back"])}</p>'
            f'</details>'
            f'<div class="qz-grade" hidden><p>{_t("Did you know it?")}</p>'
            f'<button type="button" class="qz-again" data-known="0"><kbd aria-hidden="true">1</kbd> {_t("Not yet")}'
            f'</button><button type="button" class="qz-known" data-known="1"><kbd aria-hidden="true">2</kbd> '
            f'{_t("I knew it")}</button></div></li>')


def signature(data: dict) -> str:
    """A short hash of the steps (and of the shuffle and the time limits, when set): saved progress of another version
    of the quiz is not applied to this one."""
    settings = {key: data[key] for key in ("shuffle", "time", "each") if data.get(key)}
    steps = [data["items"], settings] if settings else data["items"]
    return hashlib.sha256(json.dumps(steps, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


STEPS = {"card": _card, "short": _short, "question": _question, "match": _match, "order": _order}


def render_page(source: Source, title: str = "", marker: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports."""
    data = load(source)
    name = data["title"] or title.strip() or "Quiz"
    total = len(data["items"])
    steps = "".join(STEPS[item["type"]](item, number, total) for number, item in enumerate(data["items"], 1))
    summary = f'<p class="qz-lead">{escape(data["summary"])}</p>' if data["summary"] else ""
    empty = f'<p class="qz-empty">{_t("This quiz has no questions yet.")}</p>' if not total else ""
    types = {item["type"] for item in data["items"]}
    moving = "order" in types
    keys = (f'<p class="qz-keys" aria-hidden="true">{_t("Keys")}: <kbd>1</kbd>–<kbd>9</kbd> {_t("choose")} · '
            f'<kbd>Enter</kbd> {_t("check / next")} · <kbd>Space</kbd> {_t("flip")} · <kbd>←</kbd> <kbd>→</kbd> '
            f'{_t("previous / next")}'
            + (f' · <kbd>Alt</kbd> <kbd>↑</kbd> <kbd>↓</kbd> {_t("move an item")}' if moving else "")
            + '</p>')
    timed = _has_timer(data)
    timer = ('<div class="qz-timer" role="timer" data-t-label="Time remaining" aria-label="Time remaining" hidden>'
             '<span class="qz-clock"></span><span class="qz-fuse" aria-hidden="true"><span></span></span></div>'
             '<p class="qz-sr" aria-live="polite"></p>') if timed else ""
    gate = (f'<section class="qz-gate" hidden><p>{_t(TIMED)}</p>'
            f'<button type="button" class="qz-begin">{_t("Start")}</button></section>') if timed and total else ""
    late = f'<p class="qz-timeup" hidden>{_t("Time is up")}</p>' if timed else ""
    settings = "".join(f' data-{key}="{escape(str(data[key]))}"' for key in ("shuffle", "time", "each") if data.get(key))
    body = (marker + f'<div class="qz" data-sig="{signature(data)}" data-total="{total}"{settings}>'
            f'<header class="qz-head"><h1>{escape(name)}</h1>{summary}'
            f'<div class="qz-meter"><div class="qz-bar" role="progressbar" aria-valuemin="0" aria-valuemax="{total}" '
            f'aria-valuenow="0" data-t-label="Progress" aria-label="Progress"><span></span></div>'
            f'<span class="qz-count" aria-live="polite"></span>{timer}</div></header>'
            f'<main>{gate}<ol class="qz-steps">{steps}</ol>{empty}'
            f'<section class="qz-done" hidden aria-live="polite" tabindex="-1"><p class="qz-kicker">{_t("Your score")}'
            f'</p><p class="qz-score"></p>{late}'
            f'<div class="qz-ring" aria-hidden="true"><span></span></div>'
            f'<ol class="qz-review"></ol><p class="qz-perfect" hidden>{_t("Nothing to review: all correct.")}</p>'
            f'<div class="qz-actions"><button type="button" class="qz-redo-wrong">{_t("Review your mistakes")}</button>'
            f'<button type="button" class="qz-restart">{_t("Start again")}</button></div></section></main>'
            f'<nav class="qz-nav" hidden><button type="button" class="qz-prev">← {_t("Previous")}</button>'
            f'<span class="qz-saved" aria-live="polite"></span>'
            f'<button type="button" class="qz-go">{_t("Check")}</button></nav>{keys}</div>')
    return kind_code.page(_code_of(data), name, body, standalone=not marker)


@cache
def page_code(match: bool = False, moving: bool = False, timed: bool = False) -> kind_code.Code:
    """The page-independent part of a quiz page (kind_code.py) with these parts (matching, ordering, a timer): its
    scripts and labels, its style sheet and the editor it loads for the owner; the same bytes for every such quiz."""
    parts = match or moving
    labels = LABELS + (MATCH_LABELS if match else ()) + (ORDER_LABELS if moving else ()) + (TIMER_LABELS if timed else ())
    styles = asset("quiz.css") + (asset("quiz_parts.css") if parts else "") + (asset("quiz_timer.css") if timed else "")
    script = ((asset("quiz_parts.js") + "\n" if parts else "") + (asset("quiz_timer.js") + "\n" if timed else "")
              + asset("quiz.js") + "\n" + asset(edit_kit.BOOT))
    return kind_code.build("quiz", script, styles, labels, common=False,
                           parts=(edit_kit.code("quiz", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS),))


def _code_of(data: dict) -> kind_code.Code:
    types = {item["type"] for item in data["items"]}
    return page_code("match" in types, "order" in types, _has_timer(data))


def _has_timer(data: dict) -> bool:
    return bool(data.get("time") or data.get("each") or any(item.get("time") for item in data["items"]))


def shared_codes() -> tuple[kind_code.Code, ...]:
    """Every variant of page_code() (kind_code.shared_file)."""
    return tuple(page_code(match, moving, timed) for match in (False, True) for moving in (False, True)
                 for timed in (False, True))


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    _, form, _ = read(source)
    files: dict = kept_sources(source)
    given = text_of(source, ENTRY)
    if form == "md" and given.strip():                    # Markdown given as quiz.json: kept as quiz.md
        files[SIMPLE] = given.encode("utf-8")
        files[ENTRY] = None
    elif form == "md" and ENTRY in source:
        files[ENTRY] = None
    elif form == "json" and SIMPLE in source:             # a valid quiz.json wins: the Markdown goes
        files[SIMPLE] = None
    data = load(source)
    present = [path for path in (ENTRY, SIMPLE) if path in source and files.get(path) is not None]
    marker, built = edit_kit.editor("quiz", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS,
                                    {"quiz": data, "files": present, "title": data["title"] or title.strip()})
    files.update(built)
    files.update(kind_code.files(_code_of(data)))
    files["index.html"] = render_page(source, title, marker).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: json.dumps({"title": title, "items": []}, ensure_ascii=False)}


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(load(source)).encode("utf-8")),
}

KIND = Kind("quiz", ENTRY, render, validate, EXPORTS,
            "questions and flashcards one at a time, scored, keyboard friendly, progress kept per viewer (quiz.json "
            "or quiz.md)", blank=blank, capabilities=CAPABILITIES)
