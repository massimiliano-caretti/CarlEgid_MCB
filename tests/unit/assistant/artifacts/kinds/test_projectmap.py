"""The project map kind (kinds/projectmap.py, projectmap_text.py): the forgiving source lines, the scan's data checked,
the page (a readable outline without the script, the diagram's data, what was left out), the empty map and the
exports."""

from __future__ import annotations

import csv
import io
import json

from engine.assistant.artifacts import examples, kinds
from engine.assistant.artifacts.kinds import projectmap
from engine.assistant.artifacts.kinds.projectmap_text import data, parse, to_markdown
from tests.support.kind_pages import whole

DATA = {"version": 1, "root": "~/code/app", "name": "app", "scanned": "2026-12-14T09:30:00Z",
        "left": {"cap": 3, "rules": 1},
        "files": [
            {"p": "app/main.py", "l": "python", "s": 900, "n": 30, "i": [1, 2], "x": ["requests"], "d": ["os"], "e": 1,
             "a": "Starts <the> app."},
            {"p": "app/store.py", "l": "python", "s": 400, "n": 12, "i": [], "x": [], "d": ["sqlite3"], "e": 0, "a": ""},
            {"p": "web/main.ts", "l": "ts", "s": 300, "n": 9, "i": [], "x": ["@vue/core"], "d": [], "e": 0, "a": ""},
        ]}


def _source(extra: str = "") -> dict:
    return {"projectmap.md": "# My app\nThe service and its web page\nfolder: ~/code/app\n" + extra,
            "projectmap.json": json.dumps(DATA)}


def test_the_simple_lines():
    lines = parse("# App\nThe whole service\nfolder: ~/code/app\nexclude: tests, docs/\n")
    assert lines == {"title": "App", "subtitle": "The whole service", "folder": "~/code/app",
                     "exclude": ["tests", "docs"]}
    assert parse(to_markdown(lines)) == lines


def test_sloppy_lines_are_forgiven():
    assert parse("  Cartella: `/home/me/progetto`\n")["folder"] == "/home/me/progetto"
    assert parse("- progetto = ~/code/x")["folder"] == "~/code/x"
    assert parse("# Mappa\n~/code/sito\n")["folder"] == "~/code/sito"                  # a bare path line
    assert parse("Ordner: ./src\nignora: build; dist")["exclude"] == ["build", "dist"]
    assert parse("")["folder"] == "" and parse("# Only a title")["title"] == "Only a title"


def test_the_data_is_checked():
    value = {"files": [{"p": "/a.py", "i": [1, 5, "x", 0], "l": "cobol", "s": "big", "e": "yes"},
                       {"p": "b.py"}, "junk"], "left": {"cap": "2", "other": 9}}
    checked = data(value)
    assert [item["p"] for item in checked["files"]] == ["a.py", "b.py"]
    assert checked["files"][0]["i"] == [1] and checked["files"][0]["l"] == "python" and checked["files"][0]["s"] == 0
    assert checked["files"][0]["e"] == 1 and checked["left"] == {"cap": 2}
    assert data({"files": "no"}) is None and data([]) is None
    lines = data({"files": [{"p": "a.py", "h": "import os\x00\x1b[31m\n\tx = 1" + "y" * 2000}, {"p": "b.py", "h": 5}]})
    assert lines["files"][0]["h"].startswith("import os[31m\n\tx = 1") and len(lines["files"][0]["h"]) == 1000
    assert "h" not in lines["files"][1]


def test_the_page_lists_every_file_and_carries_the_diagram_data():
    page = whole(kinds.render("projectmap", _source(), title="ignored"))
    assert "<h1>My app</h1>" in page and "~/code/app" in page
    assert 'class="pm-outline"' in page and "<code>main.py</code>" in page and "→ store.py" in page
    assert "Starts \\u003cthe\\u003e app." in page and "<the>" not in page          # escaped in the JSON island
    assert 'id="pm-data"' in page and "<script src" not in page          # its kind code inline (a file of the version)
    assert "CarlEgidProjectLayout" in page and "files over the limit of" in page and 'data-max="1500"' in page
    assert "left out by your rules" in page
    assert 'role="toolbar" hidden' in page                                           # shown by the script


def test_without_the_scan_the_page_says_how_to_make_it():
    source = {"projectmap.md": "# Later\nfolder: ~/code/app\n"}
    assert kinds.kind("projectmap").validate(source) == []
    page = kinds.render("projectmap", source)["index.html"].decode("utf-8")
    assert "pm-empty" in page and "ask CarlEgid to map it" in page and 'id="pm-data"' in page
    assert kinds.render("projectmap", kinds.blank("projectmap", "Code"))["index.html"]


def test_problems_name_what_to_write():
    validate = kinds.kind("projectmap").validate
    assert "folder:" in validate({})[0]
    assert "folder:" in validate({"projectmap.md": "# App\nmap the code please"})[0]
    assert "projectmap.json line 1" in validate({"projectmap.md": "folder: x", "projectmap.json": "{oops"})[0]
    assert "scan" in validate({"projectmap.md": "folder: x", "projectmap.json": "[1, 2]"})[0]


def test_the_exports():
    source = _source()
    rows = list(csv.reader(io.StringIO(kinds.export("projectmap", "csv", source).content.decode("utf-8"))))
    assert rows[0][:5] == ["path", "language", "bytes", "lines", "entry point"]
    assert rows[1][0] == "app/main.py" and rows[1][4] == "yes" and rows[1][5] == "app/store.py web/main.ts"
    assert rows[2][6] == "app/main.py" and rows[3][7] == "@vue/core"
    exported = json.loads(kinds.export("projectmap", "json", source).content)
    assert exported["folder"] == "~/code/app" and len(exported["files"]) == 3
    assert kinds.export("projectmap", "md", source).content.decode("utf-8").startswith("# My app\n")
    assert kinds.export("projectmap", "html", source).ok


def test_the_showcase_example_is_a_scan():
    files = examples.source("weather_station_map")
    found = data(json.loads(files["projectmap.json"]))
    assert len(found["files"]) == 18 and any(item["e"] for item in found["files"])
    assert projectmap.folder(files) == "~/code/weather_station"
