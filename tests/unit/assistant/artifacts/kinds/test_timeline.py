"""The timeline kind (kinds/timeline.py, timeline_text.py, timeline_dates.py, assets/timeline_axis.js): the dates as
people write them, the forgiving lines, the page (a list without the script), the exports, the axis arithmetic."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import timeline
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.timeline_dates import value, when
from engine.assistant.artifacts.kinds.timeline_text import normalize, parse, to_markdown


def _p(y, m=None, d=None):
    return {"y": y, "m": m, "d": d}


@pytest.mark.parametrize("text, start, end, approx", [
    ("1969", _p(1969), None, False), ("-44", _p(-44), None, False), ("44 BC", _p(-44), None, False),
    ("44 a.C.", _p(-44), None, False), ("300 av. J.-C.", _p(-300), None, False), ("c. 1500", _p(1500), None, True),
    ("1500 circa", _p(1500), None, True), ("1969-07", _p(1969, 7), None, False), ("07/1969", _p(1969, 7), None, False),
    ("luglio 1969", _p(1969, 7), None, False), ("July 20, 1969", _p(1969, 7, 20), None, False),
    ("20/07/1969", _p(1969, 7, 20), None, False), ("20 luglio 1969", _p(1969, 7, 20), None, False),
    ("20 de julio de 1969", _p(1969, 7, 20), None, False), ("1. März 1990", _p(1990, 3, 1), None, False),
    ("1914–1918", _p(1914), _p(1918), False), ("1914-18", _p(1914), _p(1918), False),
    ("dal 1914 al 1918", _p(1914), _p(1918), False), ("1939 to 1945", _p(1939), _p(1945), False),
    ("753 a.C. – 476 d.C.", _p(-753), _p(476), False), ("XV secolo", _p(1401), _p(1500), False),
    ("15th century", _p(1401), _p(1500), False), ("anni '60", _p(1960), _p(1969), False),
    ("1960s", _p(1960), _p(1969), False), ("公元前221年", _p(-221), None, False),
])
def test_dates_as_people_write_them(text, start, end, approx):
    assert when(text) == (start, end, approx)


@pytest.mark.parametrize("text", ["hello", "20 luglio", "", "the 13 colonies", "1969-13"])
def test_what_is_not_a_date(text):
    assert when(text) is None


SOURCE = """# La corsa allo spazio
Dal primo satellite alla Luna
## URSS
- **4 ottobre 1957** – Sputnik 1: il primo satellite #satelliti
1961-04-12 | Gagarin | Il primo uomo nello spazio #uomini
## USA
1969: Apollo 11 - Armstrong e Aldrin sulla Luna #luna #uomini
  Il 20 luglio alle 20:17 UTC il modulo atterra.
3 missioni dopo, il programma si chiude.
1961–1972 | Programma Apollo
Apollo 13 | 1970 | Houston, abbiamo un problema
1958   NASA fondata
"""


def test_sloppy_lines_make_events_in_time_order():
    data = parse(SOURCE)
    assert data["title"] == "La corsa allo spazio" and data["subtitle"] == "Dal primo satellite alla Luna"
    assert data["categories"] == ["URSS", "USA"]
    assert [(event["when"], event["title"]) for event in data["events"]] == [
        ("4 ottobre 1957", "Sputnik 1"), ("1958", "NASA fondata"), ("1961–1972", "Programma Apollo"),
        ("1961-04-12", "Gagarin"), ("1969", "Apollo 11"), ("1970", "Apollo 13")]
    apollo = data["events"][4]
    assert apollo["tags"] == ["luna", "uomini"] and apollo["category"] == "USA"
    assert apollo["text"].startswith("Armstrong e Aldrin") and "3 missioni dopo" in apollo["text"]   # not year 3
    assert data["events"][2]["end"] == _p(1972)
    assert parse(to_markdown(data)) == data
    assert parse("") == {"title": "", "subtitle": "", "categories": [], "events": []}


def test_json_is_read_forgivingly_and_kept_as_markdown():
    data = normalize({"title": "T", "items": [{"year": 1492, "event": "Columbus", "description": "Bahamas"},
                                              {"start": "1914", "end": "1918", "name": "WWI", "group": "Wars"},
                                              "1969 | Moon", {"date": "never", "title": "x"}]})
    assert [(event["title"], event["end"]) for event in data["events"]] == [
        ("Columbus", None), ("WWI", _p(1918)), ("Moon", None)]
    files = kinds.render("timeline", {"timeline.md": json.dumps(data)})
    assert files["timeline.md"].decode().startswith("# T\n1492 | Columbus | Bahamas")


def test_the_page_lists_every_event_escaped_with_breaks(parse_html):
    source = {"timeline.md": "# <i>T</i>\n" + "\n".join(f"{1950 + n} | E{n} <b>" for n in range(6)) +
              "\n2400 | Far future & more #x\n## Other\n2401 | Y #y"}
    html = kinds.render("timeline", source)["index.html"].decode()
    page = parse_html(html)
    assert page.self_contained() and "<b>" not in html.split("<script")[0] and "&lt;b&gt;" in html
    assert page.count("li", **{"class": "tl-ev"}) == 8 and page.count("li", **{"class": "tl-gap"}) == 1
    assert page.count("button", **{"class": "tl-chip"}) == 4                    # All, Other, #x, #y
    payload = json.loads(html.split('id="tl-data">')[1].split("</script>")[0].replace("\\u003c", "<")
                         .replace("\\u003e", ">").replace("\\u0026", "&"))
    assert payload["events"][0]["t0"] == 1950 and payload["events"][-1]["c"] == 1
    assert "This timeline has no events yet." in kinds.render("timeline", {"timeline.md": "# Empty"})["index.html"].decode()


def test_validate_blank_and_exports():
    assert "needs timeline.md" in timeline.validate({})[0]
    assert timeline.validate({"timeline.md": "# Title\nA subtitle"}) == []
    assert "no event found" in timeline.validate({"timeline.md": "# T\nsome words\nmore words"})[0]
    assert kinds.render("timeline", timeline.blank("Story"))["index.html"]
    rows = list(csv.reader(io.StringIO(kinds.export("timeline", "csv", {"timeline.md": SOURCE}).content.decode())))
    assert rows[0][:3] == ["when", "start", "end"] and rows[1][1] == "1957-10-4" and rows[3][2] == "1972"
    assert kinds.export("timeline", "md", {"timeline.md": SOURCE}).content.decode() == to_markdown(parse(SOURCE))
    assert len(json.loads(kinds.export("timeline", "json", {"timeline.md": SOURCE}).content)["events"]) == 6
    assert value(_p(1969, 7, 1)) == pytest.approx(1969.5)


AXIS = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "timeline_axis.js"), "utf8"), context);
const A = context.CarlEgidTimeAxis;
const sc = A.scale([-44, 1957, 1958, 1961, 1961, 1962, 1965, 1969, 1972]);
const out = {total: sc.total, breaks: sc.breaks.length, at: [sc.at(-44), sc.at(1957), sc.at(1972), sc.at(1960)]};
out.ticks = A.ticks(sc, 40, 90).map((tick) => tick.t);
out.lanes = A.lanes([{left: 0, right: 100}, {left: 50, right: 150}, {left: 112, right: 200}, {left: 160, right: 300}], 10);
out.one = A.scale([2000]).total;
out.stack = A.stack([100, 110, 300, 305], 200, 10, 20);
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_axis_folds_long_gaps_ticks_and_rows():
    done = subprocess.run(["node", "-e", AXIS, str(ASSETS)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["breaks"] == 1 and out["total"] < 60                             # 2001 years folded to a few
    assert out["at"][0] == 0 and out["at"][2] == out["total"] and out["at"][1] < out["at"][3] < out["at"][2]
    assert out["ticks"] == [1960, 1965, 1970]                                    # 5 years at 40 px a year, none in the fold
    assert out["lanes"]["lane"] == [0, 1, 0, 1] and out["lanes"]["count"] == 2
    assert out["one"] == 0
    # cards slide left of their stems (kept 20 px inside): 4 crowded cards in 2 rows, not 4
    assert out["stack"] == {"lane": [0, 1, 0, 1], "left": [0, 0, 210, 210], "count": 2}
