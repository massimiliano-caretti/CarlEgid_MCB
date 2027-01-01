"""
The widget compiler: a small AppliCE made into one Telegram widget (Bot API 10.4 sendWidget), with no network and
nothing hosted.

  widget = prebuilt runtime of its kind + the AppliCE's data, all inline:
    <style>core.css</style><h3>title</h3><div id="r"></div><p class="ai">AI notice</p>
    <script>var D = {data and labels}; core.js + <kind>.js</script>
  The runtimes (assets/*.js) are hand-written, with no framework: they draw from D with textContent only (the title
  and the notice are escaped here), so nothing of the AppliCE is ever read as HTML or as code. Their comment lines
  and indentation are dropped when they are inlined (the bytes are counted).

  KINDS          the AppliCE kinds with a runtime: form (the calculator: its formulas as trees, formula.py), quiz,
                 tracker (list / checklist), timeline, board (read-only: the columns and their cards)
  compile_widget(kind, source, title, language, notice, board_state=None) -> (Widget | None, why not)
                 the data is read by the kind's own reader (engine/assistant/artifacts/kinds/<kind>.load) from the
                 AppliCE's source files; the texts are cut to LEVELS[0], then once more to LEVELS[1] when the widget
                 is over a limit (limits.py); still over it: None and the reason (the caller sends a snapshot)
  runtime_size(kind) -> Size   the runtime alone (raw and after zlib), for the report and the tests
"""

from __future__ import annotations

import importlib
import json
import math
import re
from dataclasses import dataclass
from datetime import date
from functools import cache
from html import escape
from pathlib import Path
from typing import Any, Callable

from engine.core.i18n import localized, mark, msg
from engine.integrations.channels.telegram_widgets.formula import tree
from engine.integrations.channels.telegram_widgets.limits import CAPTION_CHARS, Size, measure, problem

ASSETS = Path(__file__).with_name("assets")
LEVELS = ((320, 120), (140, 60))            # (long texts, short texts): characters kept, at the first and last try
MAX_ROWS = 400                              # rows read from one AppliCE (a list longer than that is a snapshot)
DEFAULT_TITLE = "AppliCE"
_COMMENT = re.compile(r"^\s*//.*$\n?", re.M)
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_STRING = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
_SPACE = re.compile(r"\s*([^\w$\s])\s*")


@dataclass(frozen=True)
class Widget:
    kind: str
    html: str
    caption: str
    size: Size


# ----- the runtimes ----------------------------------------------------------------------------------------------

@cache
def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


@cache
def runtime(kind: str) -> str:
    """
    core.js and the kind's file without comment lines, indentation and the spaces around punctuation outside string
    literals (the line breaks are kept, so no statement ever joins the next one; the runtimes hold no regular
    expression with a space or a quote in it).
    """
    code = _COMMENT.sub("", _asset("core.js") + "\n" + _asset(f"{KINDS[kind][1]}.js"))
    return "\n".join(_tight(line) for line in code.splitlines() if line.strip())


def _tight(line: str) -> str:
    parts = _STRING.split(line.strip())
    return "".join(part if index % 2 else _SPACE.sub(r"\1", part) for index, part in enumerate(parts))


@cache
def css() -> str:
    return "".join(line.strip() for line in _CSS_COMMENT.sub("", _asset("core.css")).splitlines())


def runtime_size(kind: str) -> Size:
    return measure(f"<style>{css()}</style><script>{runtime(kind)}</script>")


# ----- the data of each kind -------------------------------------------------------------------------------------

def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").replace("\x00", "").split())


def _cut(value: Any, limit: int) -> str:
    text = _clean(value)
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _number(value: Any) -> int | float:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _step(value: int | float) -> int | float:
    """A stepper's step when the form gives none: a tenth of the default's order of magnitude, at least 1 for a
    whole number (5 -> 1, 250000 -> 10000, 3.5 -> 0.1, 0.125 -> 0.01)."""
    if not value:
        return 1
    step = 10 ** (math.floor(math.log10(abs(value))) - 1)
    return max(1, int(step)) if float(value).is_integer() else step


class _TooBig(Exception):
    pass


def _rows(items: list) -> list:
    """All the rows, or none: a list longer than MAX_ROWS is never shown cut (the snapshot shows it whole)."""
    if len(items) > MAX_ROWS:
        raise _TooBig(f"{len(items)} rows (a widget shows at most {MAX_ROWS})")
    return items


def _days(text: Any) -> int | str:
    try:
        return (date.fromisoformat(str(text)) - date(1970, 1, 1)).days
    except ValueError:
        return "t"                                       # today, as the page does with "today"


def _form(data: dict, long: int, short: int) -> dict:
    from engine.assistant.artifacts.kinds.form import signature

    fields = []
    for field in _rows(data["fields"]):
        kind, value = field["type"], field.get("default")
        item: dict[str, Any] = {"i": field["id"], "l": _cut(field["label"], short), "k": kind}
        if kind == "select":
            options = field.get("options") or [{"label": "", "value": ""}]
            values = [option["value"] for option in options]
            item.update(o=values, ol=[_cut(option["label"], short) for option in options],
                        v=values.index(value) if value in values else 0)
        elif kind == "check":
            item["v"] = bool(value)
        elif kind == "date":
            item.update(v="t" if value in (None, "", "today") else _days(value), s=1)
        elif kind == "text":
            item["v"] = _cut(value, short)
        else:
            item.update(v=_number(value), s=field.get("step") or _step(_number(value)))
            item.update({key: field[name] for key, name in (("a", "min"), ("b", "max")) if field.get(name) is not None})
        fields.append(item)
    outputs = [{"i": output["id"], "l": _cut(output["label"], short), "t": tree(output["formula"]),
                "f": output.get("format") or "number"} for output in _rows(data["outputs"])]
    return {"g": signature(data), "f": fields, "o": outputs}


def _quiz(data: dict, long: int, short: int) -> dict:
    items = []
    for item in _rows(data["items"]):
        if item.get("type") == "question":
            made = {"t": _cut(item["text"], long), "c": [_cut(choice, short) for choice in item["choices"]],
                    "a": list(item["answer"])}
            if item.get("explain"):
                made["e"] = _cut(item["explain"], long)
        else:
            made = {"f": _cut(item.get("front"), long), "b": _cut(item.get("back"), long)}
        items.append(made)
    return {"q": items}


def _tracker(data: dict, long: int, short: int) -> dict:
    groups: list[str] = []
    rows = []
    for item in _rows(data["items"]):
        group = _cut(item.get("part") or item.get("phase") or "", short)
        if group and group not in groups:
            groups.append(group)
        words = " — ".join(part for part in (_clean(item.get("id")), _clean(item.get("text"))) if part)
        rows.append([_cut(f"{item['number']}. {words}", long), 1 if item.get("status") == "done" else 0,
                     groups.index(group) if group else -1])
    return {"g": groups, "i": rows}


def _timeline(data: dict, long: int, short: int) -> dict:
    return {"e": [[_cut(event.get("when"), 40), _cut(event.get("title"), short), _cut(event.get("text"), long),
                   _cut(event.get("category"), 40)] for event in _rows(data["events"])]}


def _board(data: dict, long: int, short: int) -> dict:
    return {"c": [[_cut(column.get("title"), 40),
                   [[_cut(card.get("text"), long), _clean(card.get("due"))[:20],
                     [_cut(tag, 30) for tag in card.get("tags") or []][:5]] for card in _rows(column.get("cards") or [])]]
                  for column in _rows(data["columns"])]}


# kind -> (the module of its reader, engine/assistant/artifacts/kinds/<module>.load; its runtime; its data; its labels)
KINDS: dict[str, tuple[str, str, Callable[[dict, int, int], dict], tuple]] = {
    "form": ("form", "form", _form, (("r", mark("Results")),)),
    "quiz": ("quiz", "quiz", _quiz, (
        ("q", mark("Question {n} of {total}")), ("c", mark("Card {n} of {total}")), ("one", mark("Choose one answer")),
        ("all", mark("Choose all that apply")), ("ck", mark("Check")), ("ok", mark("That's right")), ("no", mark("Not quite")),
        ("sh", mark("Show the answer")), ("sc", mark("{right} of {total}")), ("ag", mark("Start again")))),
    "tracker": ("tracker", "tracker", _tracker, (("dn", mark("{done} of {total} done")),)),
    "timeline": ("timeline", "timeline", _timeline, ()),
    "board": ("kanban", "board", _board, ()),
}


def _labels(kind: str, language: str | None) -> dict[str, str]:
    """The runtime's labels in the reader's language; a template keeps its {placeholders} for the runtime."""
    found = {}
    for key, english in KINDS[kind][3]:
        names = re.findall(r"\{(\w+)\}", english)
        found[key] = localized(msg(english, **{name: "{" + name + "}" for name in names}), language)
    return found


# ----- the widget ------------------------------------------------------------------------------------------------

def assemble(kind: str, data: dict, title: str, notice: str) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return (f"<style>{css()}</style><h3>{escape(title)}</h3><div id=\"r\"></div><p class=\"ai\">{escape(notice)}</p>"
            f"<script>var D={payload};\n{runtime(kind)}</script>")


def caption(title: str, notice: str) -> str:
    return f"{title}\n{notice}"[:CAPTION_CHARS]


def compile_widget(kind: str, source: dict, title: str, language: str | None, notice: str,
                   board_state: list | None = None) -> tuple[Widget | None, str]:
    """The widget of an AppliCE, or (None, why): a kind with no runtime, data it cannot read, or over the limits."""
    if kind not in KINDS:
        return None, f"no widget for the {kind} kind"
    module, _, shape, _ = KINDS[kind]
    try:
        loaded = importlib.import_module(f"engine.assistant.artifacts.kinds.{module}").load(dict(source))
    except Exception as exc:                          # a source the kind's own reader refuses: the snapshot shows it
        return None, f"its data could not be read: {exc}"
    if kind == "form" and importlib.import_module("engine.assistant.artifacts.kinds.form_text").collecting(loaded):
        return None, "a form that collects responses is answered on its page"
    if kind == "board" and board_state:
        loaded = {**loaded, "columns": board_state}   # the board as its viewers left it
    name = _cut(title or loaded.get("title") or DEFAULT_TITLE, 120)
    reason = ""
    for long, short in LEVELS:
        try:
            data = {"L": _labels(kind, language), **shape(loaded, long, short)}
        except Exception as exc:                      # too many rows, or a board state of another shape
            return None, str(exc) if isinstance(exc, _TooBig) else f"its data could not be read: {exc}"
        html = assemble(kind, data, name, notice)
        reason = problem(html)
        if not reason:
            return Widget(kind, html, caption(name, notice), measure(html)), ""
    return None, reason
