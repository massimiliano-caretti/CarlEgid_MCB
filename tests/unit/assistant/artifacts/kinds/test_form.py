"""The form kind (kinds/form.py, form_text.py, form_formula.py, assets/form_eval.js): the forgiving lines, the formula
checks and their repairs, the page (real controls, escaped), the exports, and the safe evaluator in the page."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import form
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.form_formula import check, repair, slug
from engine.assistant.artifacts.kinds.form_text import normalize, parse, problems, to_markdown
from tests.support.kind_pages import whole

SOURCE = """# Tip calculator
Split a restaurant bill

field: bill | Bill | number | 84,50
field: tip | Tip % | slider(0, 30, 1) | 12
field: people | People | select(1, 2, 3, 4, 5, 6) | 2
field: round_up | Round up | check | no
out: Per person | if(round_up, ceil(total / people), total / people) | euro
out: Total | bill * (1 + tip%) | euro
"""


def test_the_simple_lines():
    data = parse(SOURCE)
    assert data["title"] == "Tip calculator" and data["subtitle"] == "Split a restaurant bill"
    assert [field["id"] for field in data["fields"]] == ["bill", "tip", "people", "round_up"]
    bill, tip, people, check_field = data["fields"]
    assert bill["type"] == "number" and bill["default"] == 84.5
    assert (tip["type"], tip["min"], tip["max"], tip["step"], tip["default"]) == ("slider", 0, 30, 1, 12)
    assert [option["value"] for option in people["options"]] == [1, 2, 3, 4, 5, 6] and people["default"] == 2
    assert check_field["type"] == "check" and check_field["default"] is False
    assert [(out["id"], out["format"]) for out in data["outputs"]] == [("per_person", "EUR"), ("total", "EUR")]
    assert problems(data) == []
    assert parse(to_markdown(data)) == data


def test_sloppy_lines_are_forgiven():
    text = """   # Preventivo
  - campo:   Prezzo   |  numero |  1.200,50
  * Sconto | cursore(0, 50) | 10%
  1. field: tipo | Tipo | scelta(Base=1, Premium=2) | Premium
  campo: Data consegna | data | oggi
  - Urgente | casella | sì
  campo: Note | testo
  Totale = prezzo × (1 − sconto%) + if(urgente; 30; 0)
  risultato: Totale (IVA) | totale * 1.22 | €
  out: tipo * 2 | Doppio
  out: Consegna | data_consegna + 7 | data
"""
    data = parse(text)
    fields = {field["id"]: field for field in data["fields"]}
    assert list(fields) == ["prezzo", "sconto", "tipo", "data_consegna", "urgente", "note"]
    assert fields["prezzo"]["default"] == 1200.5 and fields["sconto"]["default"] == 10
    assert fields["sconto"]["type"] == "slider" and fields["tipo"]["default"] == 2
    assert fields["data_consegna"]["default"] == "today" and fields["urgente"]["default"] is True
    assert fields["note"]["type"] == "text" and fields["note"]["default"] == ""
    outputs = {output["id"]: output for output in data["outputs"]}
    assert outputs["totale"]["formula"] == "prezzo * (1 - sconto%) + if(urgente, 30, 0)"
    assert outputs["totale_iva"]["format"] == "EUR" and outputs["doppio"]["formula"] == "tipo * 2"
    assert outputs["consegna"]["format"] == "date"
    assert problems(data) == []


def test_formulas_checked_and_repaired():
    assert check("min(a, b) * 2 + pow(c, 2)") == (["a", "b", "c"], "")
    assert check("-x^2 + 5% > 0 and not done")[1] == ""
    assert check("if(a > 1, \"big\", 'small')")[1] == ""
    assert "unknown function 'sqr'" in check("sqr(4)")[1]
    assert "pow() takes 2 values" in check("pow(2)")[1]
    assert check("2 +")[1] == "the formula ends too soon"
    assert "out of place" in check("2 3")[1]
    assert "not understood" in check("a # b")[1]
    assert check("")[1] == "the formula is empty"
    assert repair("=Loan amount × Rate ÷ 12", {"Loan amount": "loan_amount", "Rate": "rate"}) == \
        "loan_amount * Rate / 12"
    assert slug("Loan amount (€)") == "loan_amount" and slug("Età media") == "età_media"


def test_problems_name_the_unknown_and_the_loops():
    data = parse("field: price | Price | number | 10\nout: A | prise * 2\nout: B | c + 1\nout: C | b * 2\n"
                 "out: D | price +")
    found = problems(data)
    assert any("unknown name 'prise' (did you mean 'price'?)" in problem for problem in found)
    assert sum("depends on itself" in problem for problem in found) == 2
    assert any("ends too soon" in problem for problem in found)


def test_empty_and_odd_sources():
    assert parse("") == {"title": "", "subtitle": "", "fields": [], "outputs": [], "mode": "", "message": "",
                         "limit": None, "another": True}
    assert parse("# Only a title")["title"] == "Only a title"
    data = parse("field: max | Max | number | 3\nfield: Max | number | 4\nout: max * 2")
    assert [field["id"] for field in data["fields"]] == ["max", "max_2"]
    assert data["outputs"][0]["label"] and data["outputs"][0]["id"] not in ("max", "max_2")


def test_json_is_read_forgivingly_and_kept_as_markdown():
    value = {"title": "BMI", "inputs": [{"name": "weight", "label": "Weight", "type": "number", "default": 70},
                                        {"name": "height", "label": "Height", "min": 120, "max": 220, "value": 175},
                                        {"label": "Sport", "options": ["yes", "no"]},
                                        {"name": "ok", "label": "OK", "default": True}],
             "results": [{"label": "BMI", "formula": "weight / (height/100)^2", "format": "number"}]}
    data = normalize(value)
    assert [field["type"] for field in data["fields"]] == ["number", "slider", "select", "check"]
    assert data["fields"][1]["default"] == 175 and data["fields"][3]["default"] is True
    assert data["outputs"][0]["formula"] == "weight / (height/100)^2"
    files = kinds.render("form", {"form.md": json.dumps(value)})
    assert parse(files["form.md"].decode()) == data
    assert normalize(json.loads(kinds.export("form", "json", {"form.md": SOURCE}).content)) == parse(SOURCE)


def test_the_page_draws_real_controls_escaped(parse_html):
    source = {"form.md": SOURCE.replace("Tip calculator", "<b>Tip</b>") + "field: n | Name <i> | text | <x>\n"}
    html = whole(kinds.render("form", source))
    page = parse_html(html)
    assert page.self_contained() and "<b>Tip" not in html and "&lt;b&gt;Tip" in html and "<i>" not in html.split("<script")[0]
    assert page.count("input", type="range") == 1 and page.count("select") == 1 and page.count("input", type="checkbox") == 1
    assert page.count("label") == 5 and page.count("div", **{"class": "fm-out fm-main"}) == 1
    payload = json.loads(html.split('id="fm-data">')[1].split("</script>")[0].replace("\\u003c", "<")
                         .replace("\\u003e", ">").replace("\\u0026", "&"))
    assert payload["sig"] == form.signature(parse(source["form.md"])) and len(payload["outputs"]) == 2
    assert "eval(" not in html and "Function(" not in html
    assert "This form has no fields yet." in kinds.render("form", {"form.md": "# Empty"})["index.html"].decode()


def test_validate_blank_exports_and_capability():
    assert "needs form.md" in form.validate({})[0]
    assert form.validate({"form.md": SOURCE}) == [] and form.validate({"form.md": "# T\nA note"}) == []
    assert "no field found" in form.validate({"form.md": "# T\nsome words\nmore words"})[0]
    assert "unknown name" in form.validate({"form.md": "field: a | A | number | 1\nout: X | b + 1"})[0]
    assert kinds.render("form", form.blank("Calc"))["index.html"]
    assert kinds.export("form", "md", {"form.md": SOURCE}).content.decode() == to_markdown(parse(SOURCE))
    assert kinds.kind("form").capabilities == {"storage": True}
    assert form.signature(parse(SOURCE)) != form.signature(parse(SOURCE.replace("select(1, 2", "select(1, 9")))


def test_no_eval_in_the_page_scripts():
    for name in ("form_eval.js", "form.js"):
        code = (Path(ASSETS) / name).read_text(encoding="utf-8")
        assert "eval(" not in code and "Function(" not in code and "new Function" not in code


EVAL = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "form_eval.js"), "utf8"), context);
const F = context.CarlEgidFormula;
const values = {a: 2, b: 3, kind: "Fixed", on: 1, off: 0, d: 20000};
const run = (text) => { const code = F.compile(text); return code.error ? "error: " + code.error : F.run(code.tree, (n) => values[n]); };
const cases = ["1 + 2 * 3", "(1 + 2) * 3", "2^3^2", "-2^2", "2 ** 3", "10 / 4", "50%", "a * b", "A * B",
  "min(a, b, 1)", "max(a, b)", "round(2.675, 2)", "round(1234.5)", "pow(a, b)", "sqrt(16)", "abs(-3)",
  "if(a > b, 1, 2)", "if(on, 'yes', 'no')", "if(off, 1)", "se(a < b; 10; 20)", "kind = 'fixed'", "kind != \"Fixed\"",
  "a >= 2 and b < 3", "a = 2 or b = 0", "not off", "floor(2.7) + ceil(2.1)", "mod(-7, 3)", "sum(1, 2, 3)", "avg(2, 4)",
  "ln(exp(1))", "log(1000)", "missing + 1", "kind * 2", "1 / 0", "d + 7", "'a' + 'b'",
  "2 +", "foo(1)", "pow(1)", "a b", "constructor", "__proto__ + 1", "toString(1)", "x.y"];
const out = {};
for (const text of cases) { const r = run(text); out[text] = typeof r === "number" && !isFinite(r) ? String(r) : r; }
out.names = F.compile("Rate * rate + loan_amount + età").names;
out.today = F.today() > 20000;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_evaluator_is_safe_and_right():
    done = subprocess.run(["node", "-e", EVAL, str(ASSETS)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    expected = {"1 + 2 * 3": 7, "(1 + 2) * 3": 9, "2^3^2": 512, "-2^2": -4, "2 ** 3": 8, "10 / 4": 2.5, "50%": 0.5,
                "a * b": 6, "A * B": 6, "min(a, b, 1)": 1, "max(a, b)": 3, "round(2.675, 2)": 2.68, "round(1234.5)": 1235,
                "pow(a, b)": 8, "sqrt(16)": 4, "abs(-3)": 3, "if(a > b, 1, 2)": 2, "if(on, 'yes', 'no')": "yes",
                "if(off, 1)": 0, "se(a < b; 10; 20)": 10, "kind = 'fixed'": 1, "kind != \"Fixed\"": 0,
                "a >= 2 and b < 3": 0, "a = 2 or b = 0": 1, "not off": 1, "floor(2.7) + ceil(2.1)": 5, "mod(-7, 3)": 2,
                "sum(1, 2, 3)": 6, "avg(2, 4)": 3, "ln(exp(1))": 1, "log(1000)": 3, "missing + 1": "NaN",
                "kind * 2": "NaN", "1 / 0": "Infinity", "d + 7": 20007, "'a' + 'b'": "ab", "constructor": "NaN",
                "__proto__ + 1": "NaN"}
    for text, value in expected.items():
        assert out[text] == (pytest.approx(value) if isinstance(value, float) else value), text
    for text in ("2 +", "foo(1)", "pow(1)", "a b", "toString(1)", "x.y"):
        assert str(out[text]).startswith("error:"), text
    assert out["names"] == ["rate", "loan_amount", "età"] and out["today"] is True
