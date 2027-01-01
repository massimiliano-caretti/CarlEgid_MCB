"""
The page of a form that collects responses (form_text.collecting: 'mode: collect', or fields and no result), as
Google Forms, Typeform or Tally make them: one column of questions, each with its label, a * when it is required, its
hint and, once checked, its error under it; Submit; a confirmation with the author's message and "Submit another
response". The calculator page (kinds/form.py) is left exactly as it was: this module, assets/form_collect.css and
assets/form_collect.js reach only a collecting form's page.

  render_body(data, name)   the escaped markup: every field as a real control (text, long text, e-mail, number,
                            slider, dropdown, single choice, multiple choice, rating, date, checkbox, file), with
                            aria-required, aria-describedby (hint) and the error the script ties to it
  payload(data)             the #fm-data island the script reads: {collect, fields: [{id, type, required, min, max,
                            pattern, accept, options}], another}
  LABELS                    the page's words (the #carlegid-texts island), on top of the calculator's
The responses go to the engine (window.carlegid.form.submit, runtime/form_responses.py), which checks them again.
"""

from __future__ import annotations

import json
from html import escape

from engine.assistant.artifacts.kinds.form_text import CHOICES, MAX_FILE_MB
from engine.assistant.artifacts.kinds.form_answers import MAX_LONG, MAX_SHORT
from engine.assistant.artifacts.kinds.page_text import span
from engine.assistant.artifacts.kinds.theme import json_island
from engine.core.i18n import mark

THANKS = mark("Thank you: your response has been recorded.")
LABELS = (
    mark("Submit"), mark("Sending…"), mark("Response sent"), mark("Submit another response"), mark("Required"),
    mark("This answer is required"), mark("Enter a valid e-mail address"), mark("Not a number"),
    mark("At least {value}"), mark("At most {value}"), mark("At least {count} characters"),
    mark("At most {count} characters"), mark("The answer does not have the expected format"),
    mark("The file is larger than {size} MB"), mark("Accepted files: {types}"), mark("Choose…"),
    mark("Up to {size} MB"), mark("{count} answers need attention"), mark("One answer needs attention"),
    mark("Not sent: {reason}"),
    mark("This is a preview: nothing was sent"), mark("Open this form in CarlEgid to send it"), THANKS,
    mark("{done} of {total} answered"), mark("Form"), mark("This form has no fields yet."),
)


def _required(field: dict) -> str:
    return ' aria-required="true"' if field.get("required") else ""


def _star(field: dict) -> str:
    return '<span class="fm-star" aria-hidden="true"> *</span>' if field.get("required") else ""


def _number(value) -> str:
    return "" if value is None else str(value)


def _choices(field: dict, kind: str) -> str:
    name = escape(field["id"])
    chosen = field["default"] if kind == "radio" else field["default"] or []
    out = ""
    for index, option in enumerate(field["options"]):
        ticked = option["value"] == chosen if kind == "radio" else option["value"] in chosen
        out += (f'<label class="fm-option"><input type="{"radio" if kind == "radio" else "checkbox"}" name="{name}" '
                f'id="f-{name}-{index}" value="{index}"{" checked" if ticked else ""}><span>'
                f'{escape(option["label"])}</span></label>')
    return f'<div class="fm-options">{out}</div>'


def _rating(field: dict) -> str:
    name, top = escape(field["id"]), int(field.get("max") or 5)
    stars = top <= 5
    points = "".join(
        f'<label class="fm-point"><input type="radio" name="{name}" id="f-{name}-{value}" value="{value}"'
        f'{" checked" if field["default"] == value else ""}><span aria-hidden="true">{"★" if stars else value}</span>'
        f'<span class="fm-sr">{value}</span></label>' for value in range(1, top + 1))
    return f'<div class="fm-scale{" fm-stars" if stars else ""}">{points}</div>'


def _group(field: dict, inner: str, described: str) -> str:
    """A question answered with several controls (radio, multi, rating): a fieldset whose legend is its label."""
    name, kind = escape(field["id"]), field["type"]
    role = "radiogroup" if kind in ("radio", "rating") else "group"
    return (f'<fieldset class="fm-field fm-{kind}" data-id="{name}" id="f-{name}" role="{role}"{_required(field)}'
            f'{described}><legend>{escape(field["label"])}{_star(field)}</legend>{inner}')


def _control(field: dict, ref: str) -> str:
    kind, name = field["type"], escape(field["id"])
    if kind == "long":
        limit = min(field.get("max") or MAX_LONG, MAX_LONG)
        return f'<textarea {ref} rows="4" maxlength="{limit}">{escape(str(field["default"] or ""))}</textarea>'
    if kind in ("text", "email"):
        limit = min(field.get("max") or MAX_SHORT, MAX_SHORT)
        extra = ' autocomplete="email" spellcheck="false" inputmode="email"' if kind == "email" else ""
        return (f'<input type="{"email" if kind == "email" else "text"}" {ref} maxlength="{limit}"{extra} '
                f'value="{escape(str(field["default"] or ""))}">')
    if kind == "number":
        return f'<input type="text" inputmode="decimal" autocomplete="off" spellcheck="false" {ref} value="{escape(_number(field["default"]))}">'
    if kind == "slider":
        bounds = " ".join(f'{key}="{escape(_number(field[key]))}"' for key in ("min", "max", "step")
                          if field[key] is not None)
        return (f'<div class="fm-range"><input type="range" {ref} {bounds} value="{escape(_number(field["default"]))}">'
                f'<output class="fm-range-value" for="f-{name}">{escape(_number(field["default"]))}</output></div>')
    if kind == "select":
        options = "".join(f'<option value="{index}">{escape(option["label"])}</option>'
                          for index, option in enumerate(field["options"]))
        return f'<select {ref}><option value="" data-t="Choose…">Choose…</option>{options}</select>'
    if kind == "date":
        return f'<input type="date" {ref} value="{escape("" if field["default"] == "today" else field["default"])}">'
    if kind == "check":
        return (f'<span class="fm-switch"><input type="checkbox" {ref}{" checked" if field["default"] else ""}>'
                '<span class="fm-knob" aria-hidden="true"></span></span>')
    if kind == "file":
        accept = ",".join("." + extension for extension in field.get("accept") or [])
        return f'<input type="file" {ref}' + (f' accept="{escape(accept)}"' if accept else "") + ">"
    return f'<input type="text" {ref}>'


def _file_note(field: dict) -> str:
    size = min(field.get("max") or MAX_FILE_MB, MAX_FILE_MB)
    types = ", ".join(extension.upper() for extension in field.get("accept") or [])
    return (f'<p class="fm-hint fm-limits">{escape(types) + " · " if types else ""}'
            f'{span("Up to {size} MB", size=size)}</p>')


def _field(field: dict) -> str:
    name, kind = escape(field["id"]), field["type"]
    hint = f'<p class="fm-hint" id="h-{name}">{escape(field["hint"])}</p>' if field["hint"] else ""
    described = f' aria-describedby="h-{name}"' if field["hint"] else ""
    if kind in ("radio", "multi", "rating"):
        inner = _rating(field) if kind == "rating" else _choices(field, kind)
        return _group(field, hint + inner, described) + "</fieldset>"
    ref = f'id="f-{name}" name="{name}"{described}{_required(field)}'
    note = _file_note(field) if kind == "file" else ""
    return (f'<div class="fm-field fm-{kind}" data-id="{name}"><label for="f-{name}">{escape(field["label"])}'
            f'{_star(field)}</label>{hint}{_control(field, ref)}{note}</div>')


def _fields(data: dict) -> str:
    groups: list[tuple[str, list[dict]]] = []
    for field in data["fields"]:
        if not groups or groups[-1][0] != field["section"]:
            groups.append((field["section"], []))
        groups[-1][1].append(field)
    out = ""
    for section, fields in groups:
        legend = f'<legend>{escape(section)}</legend>' if section else ""
        out += f'<fieldset class="fm-group">{legend}{"".join(_field(field) for field in fields)}</fieldset>'
    return out


def render_body(data: dict, name: str) -> str:
    subtitle = f'<p class="fm-sub">{escape(data["subtitle"])}</p>' if data["subtitle"] else ""
    required = (f'<p class="fm-required-note"><span class="fm-star" aria-hidden="true">* </span>{span("Required")}</p>'
                if any(field.get("required") for field in data["fields"]) else "")
    message = escape(data["message"]) if data.get("message") else span(THANKS)
    again = ('<button type="button" class="fm-again">' + span("Submit another response") + "</button>"
             if data.get("another", True) else "")
    return (f'<div class="fm fm-collect"><div class="fm-progress" aria-hidden="true"><span></span></div>'
            f'<header class="fm-head"><h1>{escape(name)}</h1>{subtitle}{required}</header>'
            f'<form class="fm-fields" data-t-label="Form" aria-label="Form" novalidate>{_fields(data)}'
            f'<div class="fm-send"><button type="submit" class="fm-submit">{span("Submit")}</button>'
            '<p class="fm-status" role="status" aria-live="polite"></p></div></form>'
            '<section class="fm-done" hidden tabindex="-1" aria-labelledby="fm-done-title">'
            '<div class="fm-done-mark" aria-hidden="true"><svg viewBox="0 0 52 52"><circle cx="26" cy="26" r="24"/>'
            '<path d="M15 27l8 8 15-17"/></svg></div>'
            f'<h2 id="fm-done-title">{span("Response sent")}</h2><p class="fm-message">{message}</p>{again}</section>'
            '<p class="fm-live" aria-live="polite"></p></div>')


def payload(data: dict) -> str:
    fields = [{"id": field["id"], "type": field["type"], "required": bool(field.get("required")),
               "min": field.get("min"), "max": field.get("max"), "pattern": field.get("pattern") or "",
               "accept": field.get("accept") or [],
               "options": [option["value"] for option in field.get("options") or []]
               if field["type"] in CHOICES else []}
              for field in data["fields"]]
    return json_island(json.dumps({"collect": True, "fields": fields, "maxFile": MAX_FILE_MB,
                                   "short": MAX_SHORT, "long": MAX_LONG}, ensure_ascii=False))
