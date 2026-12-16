"""
The widget compiler of integrations.telegram.applice_widgets (engine/integrations/channels/telegram_widgets/): the
documented limits counted as Telegram counts them (32768 bytes of HTML, 4096 after zlib at level 9, 1024 of state), for
each of the five kinds the largest AppliCE that fits and the next one refused at both edges, the formulas read into the
same trees as the form page's own reader (form_eval.js, run in node), the title and the data never read as HTML, and
every runtime run in node against a small fake DOM: it draws, answers taps, makes no form control and keeps at most
1024 bytes of state. Nothing reaches Telegram.
"""

from __future__ import annotations

import json
import random
import shutil
import string
import subprocess
import zlib
from pathlib import Path

import pytest

from engine.integrations.channels.telegram_widgets.compiler import KINDS, assemble, compile_widget, runtime, runtime_size
from engine.integrations.channels.telegram_widgets.formula import tree
from engine.integrations.channels.telegram_widgets.limits import HTML_BYTES, STATE_BYTES, ZLIB_BYTES, measure, problem

NOTICE = "You are talking to CarlEgid, an AI system: its answers are generated automatically and can be wrong."
FORM_EVAL = Path(__file__).resolve().parents[4] / "engine" / "assistant" / "artifacts" / "kinds" / "assets" / "form_eval.js"
SAMPLES = {
    "form": {"form.md": "# Loan\nfield: amount | Amount | number | 1000\nfield: rate | Rate | slider(0,10,0.5) | 3\n"
                        "field: k | Kind | select(A=1, B=2) | B\nfield: d | Start | date | 2027-01-15\n"
                        "field: c | Insured | check | yes\nout: Total | amount * (1 + rate%) * k | euro\n"
                        "out: Twice | total * 2 | number\nout: Day | d + 1 | date"},
    "quiz": {"quiz.md": "# Sums\n## 2+2?\n- [ ] 3\n- [x] 4\n> because\n## Pick the evens\n- [x] 2\n- [ ] 3\n- [x] 4\n"
                        "## Front\nBack text"},
    "tracker": {"tracker.md": "# Release\n## Part A\n1. ⬜ UNS-1 — First\n2. ✅ Second\n## Part B\n- [x] third"},
    "timeline": {"timeline.md": "# History\n## War\n1914–1918 | WWI | The great war\n1969-07-20 | Moon | landing"},
    "board": {"kanban.md": "# Board\n## To do\n- Book venue #events @2027-03-01\n- Call Bob\n## Done\n- Plan"},
}


def _widget(kind: str, source: dict, title: str = "", language: str | None = None):
    return compile_widget(kind, source, title, language, NOTICE)


# --------------------------------------------------------------------------- #
# The limits, counted as Telegram counts them
# --------------------------------------------------------------------------- #

def test_the_limits_are_counted_as_the_server_counts_them():
    html = "<p>é</p>" * 100
    size = measure(html)
    assert size.raw == len(html.encode("utf-8")) and size.packed == len(zlib.compress(html.encode("utf-8"), 9))
    assert problem("a" * HTML_BYTES) == "" and "32768" in problem("a" * (HTML_BYTES + 1))
    assert "bytes of HTML" in problem("é" * (HTML_BYTES // 2) + "a")          # bytes of UTF-8, not characters
    noise = random.Random(7)
    text = "".join(noise.choice(string.ascii_letters) for _ in range(9000))
    fitting = max(n for n in range(5000, 6000) if len(zlib.compress(text[:n].encode(), 9)) <= ZLIB_BYTES)
    assert problem(text[:fitting]) == "" and "after zlib" in problem(text[:fitting + 1])
    assert problem("") and problem("<p>\x00</p>")
    assert problem("<p>x</p>", "s" * STATE_BYTES) == "" and problem("<p>x</p>", "s" * (STATE_BYTES + 1))


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_kind_compiles_inside_the_limits_with_the_ai_notice(kind):
    widget, why = _widget(kind, SAMPLES[kind], language="it")
    assert why == "" and widget is not None and widget.kind == kind
    assert widget.size.fits and widget.size.raw <= HTML_BYTES and widget.size.packed <= ZLIB_BYTES
    assert f'<p class="ai">{NOTICE}</p>' in widget.html and widget.caption.endswith(NOTICE)
    for banned in ("<input", "<select", "<textarea", "eval(", "Function(", "fetch(", "XMLHttpRequest", "http:", "https:",
                   "<img", "src=", "innerHTML=D", ".innerHTML=s"):
        assert banned not in widget.html, banned
    assert widget.html.count("<script>") == 1


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_each_runtime_is_a_few_kilobytes(kind):
    size = runtime_size(kind)
    assert size.raw < 8000 and size.packed < 3000, size        # the rest of the 4096 bytes is the AppliCE's
    assert "//" not in runtime(kind).replace("://", "")         # the comment lines are not sent


def test_the_title_and_the_data_are_never_read_as_html():
    source = {"tracker.md": "# T\n1. ⬜ </script><script>alert(1)</script>\n2. ⬜ <b>bold</b>"}
    widget, _ = _widget("tracker", source, title="<img src=x onerror=alert(1)>")
    assert "<h3>&lt;img src=x onerror=alert(1)&gt;</h3>" in widget.html
    data = widget.html.split("var D=", 1)[1]
    assert "</script><script>alert" not in data and "\\u003c/script>" in data and "\\u003cb>bold" in data


def test_a_kind_without_a_runtime_or_unreadable_data_says_why():
    assert _widget("page", {"index.html": "<p>x</p>"}) == (None, "no widget for the page kind")
    widget, why = compile_widget("board", SAMPLES["board"], "", None, NOTICE, board_state=[{"cards": [7]}])
    assert widget is None and why.startswith("its data could not be read")
    survey = {"form.md": "# Survey\nfield: mail | E-mail | email*\nfield: note | Note | text\n"}
    assert _widget("form", survey) == (None, "a form that collects responses is answered on its page")


def test_a_list_longer_than_a_widget_shows_is_never_cut():
    source = {"tracker.md": "\n".join(f"{i}. ⬜ item" for i in range(1, 402))}
    assert _widget("tracker", source) == (None, "401 rows (a widget shows at most 400)")


# --------------------------------------------------------------------------- #
# The 32 KB and the 4 KB edges, for each kind
# --------------------------------------------------------------------------- #

def _random(seed: int, length: int) -> str:
    noise = random.Random(seed)
    return "".join(noise.choice(string.ascii_lowercase) for _ in range(length))


def _plain(seed: int, length: int) -> str:
    return ("lorem ipsum dolor " * 40)[:length]


def _source(kind: str, n: int, text) -> dict:
    if kind == "form":
        if text is _plain:                                    # big and repetitive: the formulas' trees
            formula = " + ".join(["a"] * 100)            # 397 characters: under the 400 a formula may have
            return {"form.md": "# F\nfield: a | A | number | 1\n" + "\n".join(f"out: R{i} | {formula} | number"
                                                                               for i in range(n))}
        return {"form.md": "# F\nmode: calculator\n" + "\n".join(f"field: f{i} | {text(i, 110)} | text | {text(i + 999, 110)}"
                                               for i in range(n))}
    if kind == "quiz":
        return {"quiz.md": "# Q\n" + "\n".join(f"## {text(i, 300)}?\n- [ ] {text(i + 1, 50)}\n- [x] {text(i + 2, 50)}"
                                               for i in range(n))}
    if kind == "tracker":
        return {"tracker.md": "# T\n" + "\n".join(f"{i + 1}. ⬜ {text(i, 300)}" for i in range(n))}
    if kind == "timeline":
        return {"timeline.md": "# T\n" + "\n".join(f"{1000 + i} | {text(i, 50)} | {text(i + 1, 300)}" for i in range(n))}
    return {"kanban.md": "# B\n## Column\n" + "\n".join(f"- {text(i, 270)}" for i in range(n))}


def _largest(kind: str, text, most: int) -> int:
    def fits(n: int) -> bool:
        return _widget(kind, _source(kind, n, text))[0] is not None
    low, high = 1, most
    assert fits(low) and not fits(high)
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if fits(middle) else (low, middle - 1)
    return low


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_the_32_kb_edge(kind):
    most = 30 if kind == "form" else 400
    n = _largest(kind, _plain, most)
    widget, _ = _widget(kind, _source(kind, n, _plain))
    refused, why = _widget(kind, _source(kind, n + 1, _plain))
    assert HTML_BYTES - 4000 < widget.size.raw <= HTML_BYTES and widget.size.packed <= ZLIB_BYTES
    assert refused is None and why.endswith(f"bytes of HTML (at most {HTML_BYTES})")


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_the_4_kb_edge(kind):
    n = _largest(kind, _random, 60 if kind == "form" else 400)
    widget, _ = _widget(kind, _source(kind, n, _random))
    refused, why = _widget(kind, _source(kind, n + 1, _random))
    assert ZLIB_BYTES - 400 < widget.size.packed <= ZLIB_BYTES and widget.size.raw <= HTML_BYTES
    assert len(zlib.compress(widget.html.encode("utf-8"), 9)) == widget.size.packed
    assert refused is None and why.endswith(f"bytes after zlib (at most {ZLIB_BYTES})")


def test_texts_are_cut_once_more_before_giving_up():
    widget, _ = _widget("tracker", _source("tracker", _largest("tracker", _random, 400), _random))
    assert widget is not None and "…" in widget.html                  # the shorter texts made it fit
    assert len(json.loads(widget.html.split("var D=", 1)[1].split(";\n", 1)[0])["i"][0][0]) <= 140


# --------------------------------------------------------------------------- #
# In node: the formulas and the runtimes
# --------------------------------------------------------------------------- #

node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

FAKE_DOM = r"""
const html = require("fs").readFileSync(0, "utf8");
const code = html.split("<script>")[1].split("</script>")[0];
const made = [];
function El(tag) { this.tag = tag; this.kids = []; this.className = ""; this.t = ""; this.style = {}; this.on = {};
  this.disabled = false; made.push(tag); }
Object.defineProperty(El.prototype, "textContent", { get() { return this.t + this.kids.map(k => k.textContent).join(""); },
  set(v) { this.t = String(v); this.kids = []; } });
Object.defineProperty(El.prototype, "innerHTML", { set(v) { if (v !== "") throw new Error("HTML set"); this.t = "";
  this.kids = []; } });
El.prototype.appendChild = function (k) { this.kids.push(k); return k; };
El.prototype.addEventListener = function (type, f) { (this.on[type] = this.on[type] || []).push(f); };
El.prototype.all = function (out = []) { this.kids.forEach(k => { out.push(k); k.all(out); }); return out; };
const root = new El("div"), store = {};
globalThis.window = globalThis;
globalThis.document = { createElement: t => new El(t), querySelector: () => root };
globalThis.localStorage = { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } };
let ready = 0;
globalThis.TelegramWidget = { ready() { ready++; } };
(0, eval)(code);
const views = [];
const view = () => root.all().filter(e => !e.kids.length).map(e => e.tag + (e.className ? "." + e.className : "")
  + (e.disabled ? "!" : "") + ":" + e.t);
views.push(view());
for (const step of JSON.parse(process.argv[1])) {
  const tappable = root.all().filter(e => (e.on.click || []).length && !e.disabled);
  const target = tappable.find(e => e.textContent === step) || tappable[Number(step)];
  target.on.click.forEach(f => f());
  views.push(view());
}
console.log(JSON.stringify({ views, made: [...new Set(made)], store, ready }));
"""


def _run(kind: str, steps: list[str], source: dict | None = None) -> dict:
    widget, _ = _widget(kind, source or SAMPLES[kind])
    done = subprocess.run(["node", "-e", FAKE_DOM, json.dumps(steps)], input=widget.html, capture_output=True,
                          text=True, timeout=30, env={"LANG": "C", "PATH": "/usr/bin:/bin"})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@node
def test_the_formulas_are_the_trees_of_the_form_page_s_own_reader():
    formulas = ["amount * (1 + rate%) * k", "if(a >= 2 and not b, 'x', min(1, 2))", "-x^2 + 3 ** 2", "a <> b or c != d",
                "se(a; 1; 2)", "=round(a / 3, 2)", "2 × 3 ÷ 4 − 1", "x² + y³", "true + false", "\"t\" + 'u'",
                "1.5e3 + .5", "!(a == 1) && b || c", "mod(7, 3) + sqrt(4) + avg(1, 2, 3)"]
    program = (FORM_EVAL.read_text(encoding="utf-8") + "\nconsole.log(JSON.stringify(" + json.dumps(formulas)
               + ".map(f => CarlEgidFormula.compile(f).tree)));")
    done = subprocess.run(["node", "-e", program], capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(done.stdout) == [tree(formula) for formula in formulas]
    assert tree("bad(") is None and tree("unknown(1)") is None and tree("a +") is None


@node
def test_the_form_widget_computes_with_steppers_and_keeps_its_values():
    out = _run("form", ["+", "3", "B"])                                  # amount +, rate + (the 4th tap target), B
    first, *_, last = out["views"]
    assert "span.v k:€2,060.00" in first and "span.v:4,120" in first and "span:Amount" in first
    assert "span.v k:€2,266.00" in out["views"][1]                       # amount 1000 + its step of 100
    assert "span.v:1,100" in out["views"][1]
    assert "button:A" in last and "span.v k:€1,138.50" in last           # the choice B -> A (value 2 -> 1)
    kept = json.loads(out["store"]["s"])
    assert kept["v"][:3] == [1100, 3.5, 0] and len(out["store"]["s"].encode()) <= STATE_BYTES
    assert {"input", "select", "textarea", "form"}.isdisjoint(out["made"]) and out["ready"] == 1
    assert "span.v:January 16, 2027" in first and "span.v:January 15, 2027" in first   # a date result, a date field
    assert "span:Insured" not in first and "span.m:1 / 2" in first                    # four fields a page


@node
def test_the_quiz_widget_answers_scores_and_flips_cards():
    out = _run("quiz", ["4", "›", "2", "4", "Check", "›", "Show the answer"])
    views = out["views"]
    assert "span.m:Question 1 of 3" in views[0] and "span.m:0 of 2" in views[0]
    assert "b.k:That's right" in views[1] and "button.k!:4" in views[1] and "span.m:1 of 2" in views[1]
    assert "div.m:Choose all that apply" in views[2] and "button!:Check" in views[2]
    assert "b.k:That's right" in views[5] and "span.m:2 of 2" in views[5]
    assert "div.c:Back text" in views[7] and "button:Start again" in views[7]
    assert json.loads(out["store"]["s"]) == {"p": 2, "a": "112"}


@node
def test_the_tracker_widget_ticks_items_on_the_phone_only():
    out = _run("tracker", ["0"])
    assert "div.m:2 of 3 done" in out["views"][0] and "div.m:Part A" in out["views"][0] and "div.m:Part B" in out["views"][0]
    assert "span.d:1. UNS-1 — First" in out["views"][1] and "div.m:3 of 3 done" in out["views"][1]
    assert json.loads(out["store"]["s"]) == {"p": 0, "d": "111"}


@node
def test_the_timeline_and_the_board_go_page_by_page():
    many = {"timeline.md": "# T\n" + "\n".join(f"{1900 + i} | Event {i} | text {i}" for i in range(9))}
    out = _run("timeline", ["›", "›"], many)
    assert "b:Event 0" in out["views"][0] and "span.m:1 / 3" in out["views"][0]
    assert "b:Event 8" in out["views"][2] and "button!:›" in out["views"][2]
    board = _run("board", ["Done · 1"])
    assert "button.s:To do · 2" in board["views"][0] and "div:Book venue" in board["views"][0]
    assert any(item.startswith("div.m:📅 ") and "#events" in item for item in board["views"][0])
    assert "button.s:Done · 1" in board["views"][1] and "div:Plan" in board["views"][1]
    assert json.loads(board["store"]["s"]) == {"t": 1}


@node
def test_a_state_over_1024_bytes_is_not_kept():
    source = {"tracker.md": "# T\n" + "\n".join(f"{i + 1}. ⬜ x" for i in range(1100))}
    data = {"L": {"dn": "{done} of {total} done"}, "g": [], "i": [[f"{i}", 0, -1] for i in range(1100)]}
    widget_html = assemble("tracker", data, "T", NOTICE)
    done = subprocess.run(["node", "-e", FAKE_DOM, json.dumps(["0"])], input=widget_html, capture_output=True,
                          text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["store"] == {}                        # 1100 marks: over the budget, not saved
    assert _widget("tracker", source)[0] is None                         # and such a list is never a widget
