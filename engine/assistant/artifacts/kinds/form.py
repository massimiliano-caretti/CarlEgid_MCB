"""
The form kind ("Modulo / calcolatrice"): fields to fill in and results computed live from formulas, kept per viewer.

  form.md       the simple source (form_text.parse): '# Title', 'field: name | label | type | default | hint' and
                'out: label | formula | format' lines, '## Section' headings. JSON written as its content is read
                forgivingly (form_text.normalize) and kept as form.md
  render        {"index.html": the page, the source kept}: every field is drawn here, escaped, as a real form
                control with its label and hint (number, text, select, slider, date, checkbox); assets/form_eval.js
                reads each formula into a small tree (no eval, no Function) and assets/form.js computes the results
                on every change, writes them in the viewer's language (currency, percent, date), and keeps what the
                viewer typed in the artifact's per-viewer storage (the "storage" capability, declared by the kind;
                key "form": {"sig", "values"}, sig changes when the fields do and the old values are then left)
  validate      the formulas checked as the page reads them (form_formula.check): unknown names with the nearest one,
                syntax, results that depend on themselves
  editor        for the owner or an editor only (kinds/edit_kit.py, assets/form_edit.js): add, edit, reorder,
                duplicate and delete fields (label, name, type, default, bounds, options, hint, section) and results
                (label, name, formula, format), each formula checked as it is typed by the page's own reader; the form
                beside it computes again as you type; saved as form.md
  collect       a form with fields and no result (or 'mode: collect') collects responses instead (form_collect.py,
                assets/form_collect.js / .css, only in its page): field types for answers (long text, e-mail, single and
                multiple choice, rating, file), required answers and their checks, Submit to the engine
                (runtime/form_responses.py: checked again, kept in the AppliCE's db, collection form_responses), a
                confirmation. Its owner and editors see a Responses tab (assets/form_responses.js, in the editor's
                files, so a respondent never loads it), delete a response, download them as CSV
  EXPORTS       html (the page), md (form.md), json (the data), csv (the responses, for the owner and the editors:
                the service adds them as LIVE)
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, form_collect, kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.form_answers import MAX_LONG, MAX_SHORT, csv_bytes
from engine.assistant.artifacts.kinds.form_text import MAX_FILE_MB, collecting, normalize, parse, problems, to_markdown
from engine.assistant.artifacts.kinds.page_text import span
from engine.assistant.artifacts.kinds.theme import json_island
from engine.core.i18n import mark

ENTRY = "form.md"
CAPABILITIES = {"storage": True}
LIVE = "_live/responses.json"      # every response (runtime/form_responses.py), added by the service for the csv
LABELS = (
    mark("Results"), mark("Reset"), mark("Copy the results"), mark("Copied"), mark("Saved"), mark("Not a number"),
    mark("This form has no fields yet."), mark("The formula cannot be computed"), mark("Fields"),
)
# the editor's labels (assets/form_edit.js)
EDIT_LABELS = (
    mark("Subtitle"), mark("Form"), mark("Add a field"), mark("Add a result"), mark("Label"), mark("Name in the formulas"),
    mark("Type"), mark("Number"), mark("Text"), mark("Choice list"), mark("Slider"), mark("Date"), mark("Checkbox"),
    mark("Ticked at the start"), mark("Default value"), mark("Minimum"), mark("Maximum"), mark("Step"),
    mark("Options, one per line (Label or Label=value)"), mark("Hint"), mark("Section"), mark("Formula"),
    mark("Insert a name"), mark("Format"), mark("Whole number"), mark("Percent"), mark("Euro (€)"),
    mark("US dollar ($)"), mark("Pound (£)"), mark("Yen (¥)"), mark("Swiss franc (CHF)"), mark("Write the formula"),
    mark("This formula cannot be read: {reason}"), mark("Not a field or a result: {name}"),
    mark("This result depends on itself"), mark("Results"), mark("Reset"), mark("Copy the results"),
    mark("This form has no fields yet."), mark("Fields"),
)
# the editor's labels of a collecting form (assets/form_edit_collect.js) and of its Responses tab (form_responses.js)
COLLECT_EDIT_LABELS = form_collect.LABELS + (
    mark("Long text"), mark("E-mail"), mark("Single choice"), mark("Multiple choice"), mark("Rating"),
    mark("File upload"), mark("What the form does"), mark("Automatic"), mark("Calculator"), mark("Collects responses"),
    mark("Message after sending"), mark("Maximum responses"), mark("Offer “Submit another response”"),
    mark("Minimum length"), mark("Maximum length"), mark("Scale"), mark("Accepted files (pdf, png, jpg…)"),
    mark("Maximum size (MB)"), mark("Pattern (regular expression)"),
    mark("Responses"), mark("Loading…"), mark("The responses could not be read: {reason}"), mark("Yes"), mark("No"),
    mark("{count} answers"), mark("Average: {value}"), mark("Delete this response?"), mark("Response deleted"),
    mark("Not deleted: {reason}"), mark("Cancel"), mark("Submitted"), mark("Account"), mark("File"),
    mark("Delete the response"), mark("{count} responses"), mark("at most {limit}"), mark("Refresh"),
    mark("Download CSV"), mark("No responses yet."), mark("Summary"), mark("All responses"),
    mark("Download is not available in this preview: open the AppliCE on its own page"),
)
EDIT_SCRIPTS = ("form_collect.js", "form_edit_collect.js", "form_edit.js", "form_responses.js")
EDIT_STYLES = ("form_edit.css", "form_collect.css", "form_responses.css")


def read(source: Source) -> tuple[dict, list[str]]:
    text = lenient.strip_fences(text_of(source, ENTRY))
    if ENTRY not in source:
        return parse(""), [f"a form needs {ENTRY}: lines 'field: name | label | number | 10' and "
                           "'out: label | formula | euro'"]
    if lenient.looks_like_json(text):
        found, problems_found = lenient.loads(text, ENTRY)
        data = normalize(found)
        return data, problems_found + problems(data, ENTRY)
    data = parse(text)
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(("#", "<!--"))]
    empty = [] if data["fields"] or data["outputs"] or len(lines) <= 1 else [
        f"{ENTRY}: no field found (one per line: 'field: price | Price | number | 100', then "
        "'out: Total | price * 1.22 | euro')"]
    return data, empty + problems(data, ENTRY)


def load(source: Source) -> dict:
    return read(source)[0]


def signature(data: dict) -> str:
    """Changes when the fields do (names, types, options): values kept for other fields are then left."""
    shape = [[field["id"], field["type"], [option["value"] for option in field.get("options", [])]]
             for field in data["fields"]]
    return hashlib.sha256(json.dumps(shape, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def _number_text(value) -> str:
    return "" if value is None else str(value)


def _control(field: dict) -> str:
    name, kind = escape(field["id"]), field["type"]
    ref = f'id="f-{name}" name="{name}"' + (f' aria-describedby="h-{name}"' if field["hint"] else "")
    if kind == "select":
        options = "".join(f'<option value="{escape(str(option["value"]))}"'
                          f'{" selected" if option["value"] == field["default"] else ""}>{escape(option["label"])}'
                          "</option>" for option in field["options"])
        return f'<select {ref}>{options}</select>'
    if kind == "slider":
        bounds = " ".join(f'{key}="{escape(_number_text(field[key]))}"' for key in ("min", "max", "step")
                          if field[key] is not None)
        return (f'<div class="fm-range"><input type="range" {ref} {bounds} value="{escape(_number_text(field["default"]))}">'
                f'<output class="fm-range-value" for="f-{name}">{escape(_number_text(field["default"]))}</output></div>')
    if kind == "check":
        return (f'<span class="fm-switch"><input type="checkbox" {ref}{" checked" if field["default"] else ""}>'
                '<span class="fm-knob" aria-hidden="true"></span></span>')
    if kind == "date":
        value = "" if field["default"] == "today" else field["default"]
        return f'<input type="date" {ref} value="{escape(value)}">'
    if kind == "number":
        return (f'<input type="text" inputmode="decimal" autocomplete="off" spellcheck="false" {ref} '
                f'value="{escape(_number_text(field["default"]))}">')
    return f'<input type="text" {ref} value="{escape(str(field["default"]))}">'


def _field(field: dict) -> str:
    name = escape(field["id"])
    hint = f'<p class="fm-hint" id="h-{name}">{escape(field["hint"])}</p>' if field["hint"] else ""
    return (f'<div class="fm-field fm-{field["type"]}" data-id="{name}"><label for="f-{name}">'
            f'{escape(field["label"])}</label>{_control(field)}{hint}</div>')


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


def _results(data: dict) -> str:
    if not data["outputs"]:
        return ""
    rows = "".join(f'<div class="fm-out{" fm-main" if index == 0 else ""}" data-id="{escape(output["id"])}">'
                   f'<dt>{escape(output["label"])}</dt><dd class="fm-value">—</dd></div>'
                   for index, output in enumerate(data["outputs"]))
    return (f'<section class="fm-results" data-t-label="Results" aria-label="Results"><h2>{span("Results")}</h2>'
            f'<dl>{rows}</dl><div class="fm-actions" hidden><button type="button" class="fm-copy">'
            f'{span("Copy the results")}</button><button type="button" class="fm-reset">{span("Reset")}</button>'
            '<span class="fm-note" aria-live="polite"></span></div></section>')


def _payload(data: dict) -> str:
    fields = [{key: field[key] for key in ("id", "type", "default", "min", "max", "step")}
              | {"options": [option["value"] for option in field.get("options", [])]} for field in data["fields"]]
    outputs = [{key: output[key] for key in ("id", "label", "formula", "format")} for output in data["outputs"]]
    return json_island(json.dumps({"sig": signature(data), "fields": fields, "outputs": outputs}, ensure_ascii=False))


def _collect_page(data: dict, name: str, marker: str) -> str:
    """A form that collects responses (form_collect.py): its own markup, style and script, nothing of the calculator's
    script (no formula, no values kept per viewer: nothing is stored before Submit)."""
    body = (marker + form_collect.render_body(data, name)
            + f'<script type="application/json" id="fm-data">{form_collect.payload(data)}</script>')
    return kind_code.page(page_code(True), name, body, standalone=not marker)


def render_page(source: Source, title: str = "", marker: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports."""
    data = load(source)
    name = data["title"] or title.strip() or "Form"
    if collecting(data):
        return _collect_page(data, name, marker)
    subtitle = f'<p class="fm-sub">{escape(data["subtitle"])}</p>' if data["subtitle"] else ""
    empty = "" if data["fields"] or data["outputs"] else f'<p class="fm-empty">{span("This form has no fields yet.")}</p>'
    form = (f'<form class="fm-fields" data-t-label="Fields" aria-label="Fields" novalidate>{_fields(data)}</form>'
            if data["fields"] else "")
    body = (marker + f'<div class="fm"><header class="fm-head"><h1>{escape(name)}</h1>{subtitle}</header>'
            f'<div class="fm-body{" fm-single" if not data["fields"] or not data["outputs"] else ""}">{form}'
            f'{_results(data)}</div>{empty}<p class="fm-live" aria-live="polite"></p>'
            '<div class="fm-dock" aria-hidden="true" hidden><span></span><strong></strong></div></div>'
            f'<script type="application/json" id="fm-data">{_payload(data)}</script>')
    return kind_code.page(page_code(False), name, body, standalone=not marker)


@cache
def page_code(collect: bool = False) -> kind_code.Code:
    """The page-independent part of a form page (kind_code.py), a calculator's or a form that collects responses: its
    scripts and labels, its style sheet and the editor it loads for the owner; the same bytes for every such form."""
    scripts = ("applice_kit.js", "form_collect.js") if collect else ("applice_kit.js", "form_eval.js", "form.js")
    styles = asset("form.css") + (asset("form_collect.css") if collect else "")
    return kind_code.build("form", "\n".join(asset(name) for name in scripts + (edit_kit.BOOT,)), styles,
                           form_collect.LABELS if collect else LABELS, common=False, parts=(_editor(),))


def _editor() -> tuple[str, bytes]:
    return edit_kit.code("form", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS + COLLECT_EDIT_LABELS)


def shared_codes() -> tuple[kind_code.Code, ...]:
    """Both variants of page_code() (kind_code.shared_file)."""
    return page_code(False), page_code(True)


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    if lenient.looks_like_json(lenient.strip_fences(text_of(source, ENTRY))):
        files[ENTRY] = to_markdown(load(source)).encode("utf-8")
    data = load(source)
    marker, built = edit_kit.editor("form", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS + COLLECT_EDIT_LABELS,
                                    {"form": data, "title": data["title"] or title.strip(),
                                     "limits": {"maxFile": MAX_FILE_MB, "short": MAX_SHORT, "long": MAX_LONG}})
    files.update(built)
    files.update(kind_code.files(page_code(collecting(data))))
    files["index.html"] = render_page(source, title, marker).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[1]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: f"# {title or 'Form'}\n"}


def _responses_csv(source: Source, title: str) -> ExportResult:
    """The responses as CSV (form_answers.csv_bytes), for the owner and the editors (service.export checks)."""
    data = load(source)
    if not collecting(data):
        return ExportResult(False, message="this form does not collect responses (a calculator)")
    try:
        responses = json.loads(text_of(source, LIVE) or "[]")
    except ValueError:
        responses = []
    return ExportResult(True, f"{slug(title or data['title'] or 'form')}-responses.csv", "text/csv; charset=utf-8",
                        csv_bytes(data, responses if isinstance(responses, list) else []))


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(load(source)).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "csv": Export("csv", "text/csv; charset=utf-8", _responses_csv),
}

KIND = Kind("form", ENTRY, render, validate, EXPORTS,
            "a form or calculator: fields (number, text, select, slider, date, checkbox) and results computed live "
            "from formulas, values kept per viewer; with no result, a form that collects responses (form.md)", blank=blank, capabilities=CAPABILITIES)
