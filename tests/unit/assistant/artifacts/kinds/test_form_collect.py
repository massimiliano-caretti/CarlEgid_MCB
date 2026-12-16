"""A form that collects responses (kinds/form_collect.py, form_text.py, form_answers.py): its lines in form.md and
back, when a form collects and when it stays the calculator, its page (real controls, escaped, accessible), the
calculator pages left exactly as they were, the engine's checks of the answers, and the CSV of the responses."""

from __future__ import annotations

import csv
import io
import json
import re

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import form, form_text
from engine.assistant.artifacts.kinds.form_answers import Refused, check, csv_bytes
from engine.assistant.artifacts.kinds.form_text import collecting, normalize, parse, problems, to_markdown
from engine.assistant.artifacts.runtime import form_responses
from tests.unit.assistant.artifacts.kinds.test_form import SOURCE as CALCULATOR

SIGN_UP = """# Open day
Tell us you are coming
message: Thanks, see you there!
limit: 300
another: no
## About you
field: name | Your name | text*(2, 80) | | As on your badge
field: mail | E-mail | email*
field: code | Ticket code | text | | Two letters, four digits | pattern: [A-Z]{2}[0-9]{4}|VIP
field: bio | About you | long(, 500)
## The day
field: lunch | Lunch | radio(Any, Vegetarian, Vegan)* | Any
field: days | Workshops | multi(Morning, Afternoon, Evening) | Morning, Evening
field: score | How excited? | rating(10)*
field: size | T-shirt | dropdown(S, M, L)
field: cv | Portfolio | file(pdf, png, 5)
field: ok | I agree <b>now</b> | check*
"""


def test_the_lines_of_a_collecting_form_and_back():
    data = parse(SIGN_UP)
    assert collecting(data) and (data["message"], data["limit"], data["another"]) == ("Thanks, see you there!", 300, False)
    by = {field["id"]: field for field in data["fields"]}
    assert by["name"]["required"] and (by["name"]["min"], by["name"]["max"]) == (2, 80)
    assert by["mail"]["type"] == "email" and by["mail"]["required"]
    assert by["code"]["pattern"] == "[A-Z]{2}[0-9]{4}|VIP" and not by["code"]["required"]
    assert by["bio"]["type"] == "long" and by["bio"]["max"] == 500
    assert by["lunch"]["type"] == "radio" and by["lunch"]["default"] == "Any" and by["lunch"]["required"]
    assert by["days"]["type"] == "multi" and by["days"]["default"] == ["Morning", "Evening"]
    assert (by["score"]["type"], by["score"]["min"], by["score"]["max"]) == ("rating", 1, 10)
    assert by["size"]["type"] == "select"
    assert (by["cv"]["type"], by["cv"]["accept"], by["cv"]["max"]) == ("file", ["pdf", "png"], 5)
    assert parse(to_markdown(data)) == data
    assert problems(data) == []


def test_when_a_form_collects():
    assert not collecting(parse(CALCULATOR))                                    # results: the calculator
    assert collecting(parse("# A\nfield: a | A | text"))                        # fields and no result
    assert not collecting(parse("# A\nmode: calculator\nfield: a | A | text"))
    assert collecting(parse("# A\nmode: collect\nfield: a | A | number\nout: B | a * 2"))
    assert not collecting(parse("# A")) and not collecting(parse(""))
    mixed = parse("# A\nmode: collect\nfield: a | A | number\nout: B | a * 2")
    assert any("shows no results" in problem for problem in problems(mixed))
    calc = parse("# A\nfield: a | A | number\nfield: r | R | rating\nout: B | a * 2")
    assert any("only in a form that collects" in problem for problem in problems(calc))


def test_json_with_the_new_settings():
    data = normalize({"title": "Poll", "mode": "collect", "message": "Thanks", "another": False, "fields": [
        {"id": "pick", "label": "Pick", "type": "radio", "options": ["A", "B"], "required": True},
        {"id": "many", "label": "Many", "type": "multi", "options": ["A", "B"]},
        {"id": "mail", "label": "Mail", "type": "email", "pattern": ".+@example\\.org"},
        {"id": "cv", "label": "CV", "type": "file", "accept": ["pdf"], "max": 2}]})
    assert data["mode"] == "collect" and data["another"] is False
    assert [(field["type"], field["required"]) for field in data["fields"]] == [
        ("radio", True), ("multi", False), ("email", False), ("file", False)]
    assert data["fields"][2]["pattern"] == ".+@example\\.org" and data["fields"][3]["accept"] == ["pdf"]


def test_the_page_of_a_collecting_form():
    files = kinds.render("form", {"form.md": SIGN_UP}, "Open day")
    html = files["index.html"].decode("utf-8")
    assert 'class="fm fm-collect"' in html and "form_eval" not in html and "CarlEgidFormula" not in html
    assert "I agree &lt;b&gt;now&lt;/b&gt;" in html and "<b>now</b>" not in html
    assert 'id="f-name" name="name" aria-describedby="h-name" aria-required="true" maxlength="80"' in html
    assert '<input type="email" id="f-mail" name="mail" aria-required="true"' in html
    assert re.search(r'<fieldset class="fm-field fm-radio" data-id="lunch" id="f-lunch" role="radiogroup" '
                     r'aria-required="true"><legend>Lunch<span class="fm-star"', html)
    assert 'id="f-lunch-0" value="0" checked>' in html                         # the default, preselected
    assert html.count('type="checkbox" name="days"') == 3 and 'id="f-days-2" value="2" checked' in html
    assert html.count('class="fm-point"') == 10 and 'class="fm-scale fm-stars"' not in html  # 1-10: numbers
    assert '<option value="" data-t="Choose…">Choose…</option>' in html        # a dropdown never preselects
    assert 'type="file" id="f-cv" name="cv" accept=".pdf,.png"' in html and 'data-size="5"' in html
    assert "Thanks, see you there!" in html and 'class="fm-again"' not in html  # another: no
    island = json.loads(re.search(r'<script type="application/json" id="fm-data">(.*?)</script>', html).group(1))
    assert island["collect"] is True and island["maxFile"] == form_text.MAX_FILE_MB
    assert {field["id"]: field["pattern"] for field in island["fields"]}["code"] == "[A-Z]{2}[0-9]{4}|VIP"
    texts = re.search(r'<script type="application/json" id="carlegid-texts">(.*?)</script>', html).group(1)
    assert json.loads(texts)["it"]["Submit"] == "Invia"


@pytest.mark.parametrize("files, title", [(source("mortgage_calculator"), "Mortgage"),
                                          ({"form.md": CALCULATOR}, "Tips")])
def test_a_calculator_page_is_left_as_it_was(files, title):
    html = kinds.render("form", files, title)["index.html"].decode("utf-8")
    assert "fm-collect" not in html and "CarlEgidCollect" not in html and "fm-submit" not in html
    assert "form_collect" not in html and "carlegid.form" not in html and "Submit" not in html
    texts = json.loads(re.search(r'id="carlegid-texts">(.*?)</script>', html).group(1))
    assert set(texts["it"]) <= set(form.LABELS)


def test_the_engine_checks_the_answers():
    data = parse(SIGN_UP)
    good = {"name": " Sam   Doe ", "mail": "sam@example.org", "lunch": "Vegan", "days": ["Evening", "Morning"],
            "score": 7, "ok": True, "unknown": "dropped"}
    kept = check(data, good)
    assert kept["name"] == "Sam Doe" and kept["days"] == ["Morning", "Evening"] and kept["score"] == 7
    assert kept["code"] is None and kept["bio"] is None and kept["size"] is None and "unknown" not in kept
    assert check(data, {**good, "code": "zz"})["code"] == "zz"                 # a pattern is the page's check
    for wrong in ({"name": None}, {"mail": "a@b"}, {"lunch": "Fish"}, {"score": 11}, {"score": 2.5}, {"ok": False},
                  {"bio": "x" * 501}, {"size": "XXL"}, {"days": "Morning"}, {"name": ["a"]}):
        with pytest.raises(Refused):
            check(data, {**good, **wrong})
    with pytest.raises(Refused):
        check(data, good, {"cv": ("cv.svg", b"<svg/>")})
    assert check(data, good, {"cv": ("cv.PNG", b"\x89PNG\r\n\x1a\n" + b"0" * 8)})["cv"] is None   # kept by the caller


def test_the_csv_of_the_responses():
    data = parse(SIGN_UP)
    responses = [{"submitted_at": "2026-12-16T10:00:00+00:00", "name": "=cmd|' /C calc'!A0",
                  "answers": {"name": "Zoë, \"the\" first", "lunch": "Vegan", "days": ["Morning", "Evening"],
                              "ok": True, "cv": {"asset": "a1", "name": "cv.pdf"}, "bio": "line one\nline two"}}]
    body = csv_bytes(data, responses)
    assert body.startswith("﻿".encode("utf-8"))
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    assert rows[0][:3] == ["Submitted", "Account", "Your name"]
    row = dict(zip(rows[0], rows[1]))
    assert row["Account"].startswith("'=") and row["Your name"] == 'Zoë, "the" first'
    assert row["Workshops"] == "Morning; Evening" and row["I agree <b>now</b>"] == "yes" and row["Portfolio"] == "cv.pdf"
    assert row["About you"] == "line one\nline two" and row["Lunch"] == "Vegan"
    exported = kinds.export("form", "csv", {"form.md": SIGN_UP, form.LIVE: json.dumps(responses)}, "Open day")
    assert exported.ok and exported.filename == "Open_day-responses.csv" and exported.content == body
    assert not kinds.export("form", "csv", {"form.md": CALCULATOR}, "Tips").ok


def test_the_runtime_keeps_the_same_limits_without_loading_the_kinds():
    from engine.api.routes.files import artifact_responses
    assert form_responses.MAX_RESPONSES == form_text.MAX_RESPONSES
    assert artifact_responses.MAX_FIELDS == form_text.MAX_FIELDS
    assert artifact_responses.MAX_FILE_MB == form_text.MAX_FILE_MB
