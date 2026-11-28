"""API knowledge assists: API cards, usage examples, deprecation notes, the usage_examples tool."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.coding.assist import api_cards, deprecations, usage_examples
from engine.coding.assist.api_cards import ApiCache, ApiInfo, api_card, new_names, render_card, version_header
from engine.coding.assist.deprecations import deprecation_note, parse_deprecations
from engine.coding.assist.usage_examples import find_usage_examples, render_examples
from engine.tools.framework.base import ToolContext
from engine.tools.code.usage_examples import UsageExamplesTool

PY = sys.executable


# --------------------------------------------------------------------------- #
# Name extraction
# --------------------------------------------------------------------------- #

def test_new_names_python_only_new_and_changed(tmp_path):
    before = "import json\nx = json.loads('1')\n"
    after = ("import json\nimport os.path as osp\nfrom pathlib import Path\n"
             "x = json.loads('1')\ny = osp.join('a', 'b')\nz = Path('.').read_text()\n")
    names = {item.name: item for item in new_names(tmp_path, tmp_path / "a.py", before, after)}
    assert "json.loads" not in names                        # unchanged line, already used before
    assert "os.path.join" in names and "pathlib.Path" in names
    assert names["pathlib.Path.read_text"].soft             # reached through Path(...)
    assert all(not item.stdlib or item.package in ("os", "pathlib") for item in names.values())


def test_new_names_skip_project_local_modules(tmp_path):
    (tmp_path / "helpers.py").write_text("def f():\n    return 1\n")
    after = "import helpers\nimport json\nhelpers.f()\njson.dumps({})\n"
    names = [item.name for item in new_names(tmp_path, tmp_path / "main.py", None, after)]
    assert "helpers.f" not in names and "helpers" not in names
    assert "json.dumps" in names


def test_new_names_regex_fallback_on_broken_file(tmp_path):
    after = "import json\nx = json.loads(\n"                 # half-written edit: does not parse
    names = [item.name for item in new_names(tmp_path, tmp_path / "a.py", None, after)]
    assert "json.loads" in names


def test_new_names_js_and_go(tmp_path):
    js = "import _ from 'lodash';\nimport { debounce } from 'lodash';\nconst f = require('./local');\n_.chunk([1], 1);\ndebounce(g, 5);\n"
    names = {item.name for item in new_names(tmp_path, tmp_path / "a.js", None, js)}
    assert names == {"lodash.chunk", "lodash.debounce"}
    (tmp_path / "go.mod").write_text("module example.com/me\n\ngo 1.22\n")
    go = 'package main\n\nimport (\n\t"net/http"\n\t"example.com/me/internal"\n)\n\nfunc main() { http.Get("x"); internal.Run() }\n'
    names = {item.name for item in new_names(tmp_path, tmp_path / "main.go", None, go)}
    assert names == {"net/http.Get"}


# --------------------------------------------------------------------------- #
# Python resolution (real subprocess with this interpreter, stdlib only)
# --------------------------------------------------------------------------- #

def test_api_card_python_signatures_and_hallucination(tmp_path):
    before = "import json\n"
    after = ("import json\nimport os.path\nfrom pathlib import Path\nimport surely_not_a_module_xyz\n"
             "a = json.loads('1')\nb = json.fetch_all('x')\nc = os.path.join('a', 'b')\nd = Path('.').reed_text()\n")
    cache = ApiCache()
    card = api_card(tmp_path, "app.py", before, after, cache, python=PY, budget_chars=2000)
    lines = card.splitlines()
    assert lines[0] == api_cards.HEADER
    assert any(line.startswith("- json.fetch_all: DOES NOT EXIST in json") for line in lines)
    reed = next(line for line in lines if line.startswith("- pathlib.Path.reed_text"))
    assert "DOES NOT EXIST" in reed and "read_text" in reed     # the similar real method is suggested
    assert any("surely_not_a_module_xyz" in line and "NOT INSTALLED" in line for line in lines)
    assert any("json.loads(s" in line for line in lines)
    assert any("os.path.join(" in line for line in lines)
    # missing names come first
    first_ok = next(i for i, line in enumerate(lines) if "json.loads(" in line)
    assert all("DOES NOT EXIST" not in line and "NOT INSTALLED" not in line for line in lines[first_ok:])
    # shown once per turn, again after new_turn (from the cache: no subprocess needed)
    assert api_card(tmp_path, "app.py", before, after, cache, python=PY) == ""
    cache.new_turn()
    calls = []
    original = api_cards.run_json_script
    api_cards.run_json_script = lambda *args, **kwargs: calls.append(args) or []
    try:
        assert "json.fetch_all" in api_card(tmp_path, "app.py", before, after, cache, python=PY)
    finally:
        api_cards.run_json_script = original
    assert calls == []


def test_api_card_budget_keeps_missing_lines(tmp_path):
    after = "import json\nimport os.path\na = json.nope()\nb = os.path.join('a')\nc = json.dumps({})\n"
    card = api_card(tmp_path, "app.py", None, after, ApiCache(), python=PY, budget_chars=200)
    assert len(card) <= 200
    assert "json.nope: DOES NOT EXIST" in card


def test_api_card_never_raises_and_ignores_other_languages(tmp_path):
    assert api_card(tmp_path, "notes.md", None, "import json\n", python=PY) == ""
    assert api_card(tmp_path, "a.py", None, "import json\njson.nope()\n", python="/nonexistent/python") == ""


def test_api_card_instance_attribute_not_reported_missing(tmp_path):
    pkg = tmp_path / "site"
    pkg.mkdir()
    (pkg / "fakelib_inst.py").write_text(
        "class Client:\n    def __init__(self):\n        self.headers = {}\n    def get(self, url):\n        return url\n")
    after = "import fakelib_inst\nc = fakelib_inst.Client().headers\nd = fakelib_inst.Client().gett('x')\n"
    names = new_names(tmp_path, tmp_path / "app.py", None, after)
    infos = api_cards.resolve_python(names, PY, pkg, trusted=True)   # cwd = folder of the fake library: importable
    assert infos["fakelib_inst.Client.headers"].status == "ok"
    assert infos["fakelib_inst.Client.gett"].status == "missing"
    assert "get" in infos["fakelib_inst.Client.gett"].similar


def test_render_card_ranks_third_party_before_stdlib():
    infos = [ApiInfo("os.path.join", "python", "ok", package="os", kind="function", signature="(a, *p)",
                     stdlib=True, callable=True),
             ApiInfo("pandas.DataFrame.merge", "python", "ok", package="pandas", kind="function",
                     signature="(self, right, how='inner')", version="2.2.1", callable=True)]
    card = render_card(infos)
    lines = card.splitlines()
    assert lines[1].startswith("- pandas 2.2.1  DataFrame.merge(right, how='inner')")
    assert lines[2].startswith("- stdlib  os.path.join(a, *p)")


def test_run_json_script_timeout_keeps_partial_output(tmp_path):
    script = "import json, sys, time\nprint(json.dumps({'a': 1}), flush=True)\ntime.sleep(30)\n"
    records = api_cards.run_json_script(PY, script, [], tmp_path, timeout_s=1.5)
    assert records == [{"a": 1}]


# --------------------------------------------------------------------------- #
# JS / TS resolution (.d.ts)
# --------------------------------------------------------------------------- #

def _fake_node_package(root: Path) -> None:
    pkg = root / "node_modules" / "fakelib"
    (pkg / "lib").mkdir(parents=True)
    (pkg / "package.json").write_text(json.dumps({"name": "fakelib", "version": "1.4.2", "types": "index.d.ts"}))
    (pkg / "index.d.ts").write_text(
        "export * from './lib/time';\n"
        "export declare function chunk<T>(array: T[], size?: number): T[][];\n"
        "export declare class Store {\n  constructor(name: string);\n  get(key: string): unknown;\n"
        "  set(key: string, value: unknown): void;\n}\n")
    (pkg / "lib" / "time.d.ts").write_text(
        "export declare function debounce<F extends (...args: any[]) => any>(func: F, wait?: number,\n"
        "    options?: { leading?: boolean }): F;\n")
    (pkg / "README.md").write_text("# fakelib\n\n```js\nimport { debounce } from 'fakelib';\nconst f = debounce(save, 200);\n```\n")


def test_api_card_js_from_dts(tmp_path):
    _fake_node_package(tmp_path)
    after = ("import { debounce, chunk, Store } from 'fakelib';\nimport * as fl from 'fakelib';\n"
             "debounce(save, 10);\nchunk([1, 2], 1);\nfl.debounse(save);\nnew Store('x');\n")
    card = api_card(tmp_path, "src/app.ts", None, after, ApiCache(), budget_chars=2000)
    assert "fakelib 1.4.2  export declare function chunk<T>(array: T[], size?: number): T[][]" in card
    assert "debounce<F extends (...args: any[]) => any>(func: F, wait?: number, options?: { leading?: boolean }): F" in card
    assert "fakelib.debounse: NOT FOUND in the type declarations of fakelib 1.4.2 (similar: debounce)" in card
    assert "[methods: get, set]" in card


def test_api_card_js_not_installed(tmp_path):
    (tmp_path / "node_modules").mkdir()
    card = api_card(tmp_path, "a.js", None, "const lp = require('left-pad');\nlp.pad('x', 3);\n", ApiCache())
    assert "package 'left-pad' is NOT INSTALLED in node_modules" in card


# --------------------------------------------------------------------------- #
# Version header
# --------------------------------------------------------------------------- #

def test_version_header(tmp_path):
    (tmp_path / "requirements.txt").write_text("pytest>=7\nsurely-not-installed-xyz==1.0\n")
    _fake_node_package(tmp_path)
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"fakelib": "^1.4.0", "absent": "1"}}))
    cache = ApiCache()
    line = version_header(tmp_path, PY, cache)
    assert line.startswith("Installed versions: pytest ")
    assert "fakelib 1.4.2" in line and "surely-not" not in line and "absent" not in line
    assert cache.versions[(str(tmp_path), PY)] == line                       # cached per (root, python)
    assert version_header(tmp_path, PY, cache) == line
    assert version_header(tmp_path / "missing", PY) == ""


# --------------------------------------------------------------------------- #
# Usage examples
# --------------------------------------------------------------------------- #

def test_usage_example_from_project_code(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "io_utils.py").write_text(
        "import json\n\n\ndef save(data, path):\n    text = json.dumps(data,\n"
        "                      indent=2, sort_keys=True)\n    path.write_text(text)\n")
    (tmp_path / "other.py").write_text("def dumps(x):\n    return x\n")      # a definition, not a usage
    examples = find_usage_examples(tmp_path, "json.dumps", PY, max_examples=1)
    assert examples[0].kind == "project"
    assert examples[0].source == "project: lib/io_utils.py:5"
    assert "indent=2, sort_keys=True)" in examples[0].snippet
    text = render_examples("json.dumps", examples)
    assert text.startswith("[Usage examples of json.dumps")


def test_usage_example_from_docstring_doctest(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "doclib.py").write_text(
        'def scale(values, factor=2):\n    """Scale values.\n\n    Example:\n\n    >>> scale([1, 2], factor=3)\n'
        '    [3, 6]\n    """\n    return [v * factor for v in values]\n')
    examples = find_usage_examples(site, "doclib.scale", PY, max_examples=2, exclude_files={"doclib.py"}, trusted=True)
    doc = [e for e in examples if e.kind == "docstring"]
    assert doc and ">>> scale([1, 2], factor=3)" in doc[0].snippet and "[3, 6]" in doc[0].snippet


def test_usage_example_from_node_package_readme(tmp_path):
    _fake_node_package(tmp_path)
    examples = find_usage_examples(tmp_path, "fakelib.debounce", PY)
    assert examples and examples[0].kind == "package"
    assert "debounce(save, 200)" in examples[0].snippet and "fakelib 1.4.2" in examples[0].source


def test_usage_examples_budget_and_nothing_found(tmp_path):
    assert find_usage_examples(tmp_path, "", PY) == []
    assert render_examples("x", []) == ""
    examples = [usage_examples.Example("project: a.py:1", "x" * 500, "project")] * 3
    assert len(render_examples("x", examples, budget_chars=700)) <= 700


def test_usage_examples_tool(tmp_path):
    (tmp_path / "app.py").write_text("import json\nprint(json.dumps({'a': 1}))\n")
    settings = SimpleNamespace(agent=SimpleNamespace(python_executable=Path(PY)))
    context = ToolContext("conv", "model", SimpleNamespace(settings=settings), emit=None, project_root=tmp_path)
    tool = UsageExamplesTool()
    assert tool.read_only and len(tool.description) < 300
    result = asyncio.run(tool.run({"name": "json.dumps"}, context))
    assert result.ok and "project: app.py:2" in result.output
    bad = asyncio.run(tool.run({"name": "json; rm -rf /"}, context))
    assert not bad.ok


# --------------------------------------------------------------------------- #
# Deprecations
# --------------------------------------------------------------------------- #

PYTEST_OUTPUT = """\
============================= test session starts ==============================
collected 3 items

tests/test_app.py ...                                                    [100%]

=============================== warnings summary ===============================
tests/test_app.py::test_now
  {root}/app.py:12: DeprecationWarning: datetime.datetime.utcnow() is deprecated and scheduled for removal in a future version. Use timezone-aware objects to represent datetimes in UTC: datetime.datetime.now(datetime.UTC).
    stamp = datetime.utcnow()

tests/test_app.py::test_frame
  {root}/.venv/lib/python3.12/site-packages/pandas/core/frame.py:700: FutureWarning: internal thing
    x = y

tests/test_app.py::test_other
  lib/report.py:40: PendingDeprecationWarning: old_api() will be removed; use new_api()
    old_api()

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================== 3 passed, 3 warnings in 0.12s =========================
"""


def test_parse_pytest_warnings_summary(tmp_path):
    hits = parse_deprecations(PYTEST_OUTPUT.format(root=tmp_path))
    assert [(Path(h.file).name, h.line, h.category) for h in hits] == [
        ("app.py", 12, "DeprecationWarning"), ("frame.py", 700, "FutureWarning"),
        ("report.py", 40, "PendingDeprecationWarning")]
    assert hits[0].source == "stamp = datetime.utcnow()"


def test_deprecation_note_only_changed_files(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "app.py").write_text("x = 1\n")
    (tmp_path / "lib" / "report.py").write_text("x = 1\n")
    output = PYTEST_OUTPUT.format(root=tmp_path)
    note = deprecation_note(output, {"app.py"}, tmp_path)
    assert note.startswith(deprecations.NOTE_HEAD)
    assert "- app.py:12 DeprecationWarning: datetime.datetime.utcnow()" in note
    assert "frame.py" not in note and "report.py" not in note
    both = deprecation_note(output, {str(tmp_path / "app.py"), "lib/report.py"}, tmp_path, budget=2000)
    assert "lib/report.py:40 PendingDeprecationWarning" in both
    assert len(deprecation_note(output, {"app.py", "lib/report.py"}, tmp_path, budget=300)) <= 300 + 10
    assert deprecation_note(output, {"other.py"}, tmp_path) == ""
    assert deprecation_note("all good", {"app.py"}, tmp_path) == ""


def test_deprecation_plain_python_and_node(tmp_path):
    (tmp_path / "server.js").write_text("x\n")
    plain = "/somewhere/else/checkout/tool.py:3: DeprecationWarning: the imp module is deprecated\n  import imp\n"
    assert "tool.py:3" in deprecation_note(plain, {"tool.py"}, tmp_path)
    node = ("(node:4242) [DEP0005] DeprecationWarning: Buffer() is deprecated due to security and usability issues.\n"
            "    at showFlaggedDeprecation (node:buffer:178:11)\n"
            "    at new Buffer (node:buffer:263:3)\n"
            f"    at Object.<anonymous> ({tmp_path}/server.js:3:13)\n")
    hits = parse_deprecations(node)
    assert hits[0].category == "DEP0005" and hits[0].line == 3
    assert "server.js:3 DEP0005: Buffer() is deprecated" in deprecation_note(node, {"server.js"}, tmp_path)
    unlocated = "(node:1) [DEP0040] DeprecationWarning: The `punycode` module is deprecated.\n"
    assert "location unknown" in deprecation_note(unlocated, {"server.js"}, tmp_path)
    assert deprecation_note(unlocated, {"app.py"}, tmp_path) == ""


def test_api_card_reports_invented_keyword_arguments(tmp_path):
    after = "import json\nfrom os.path import join\nx = json.loads('1', encodng='utf-8')\njoin('a', 'b')\n"
    card = api_card(tmp_path, "app.py", None, after, ApiCache(), python=PY, budget_chars=1200)
    # json.loads takes **kw: never judged; a function without **kwargs is
    assert "NO PARAMETER" not in card
    after = "import textwrap\ns = textwrap.dedent('x', strip=True)\n"
    card = api_card(tmp_path, "app.py", None, after, ApiCache(), python=PY)
    assert "- textwrap.dedent: NO PARAMETER 'strip' in stdlib (real signature: dedent(text))" in card.splitlines()


def test_go_doc_parsing_and_absent_go(tmp_path, monkeypatch):
    info = ApiInfo("net/http.Get", "go", "unknown", package="net/http", stdlib=True)
    api_cards._parse_go_doc(info, 'package http // import "net/http"\n\nfunc Get(url string) (resp *Response, err error)\n'
                                  "    Get issues a GET to the specified URL.\n")
    assert info.status == "ok" and info.signature == "func Get(url string) (resp *Response, err error)"
    assert info.doc == "Get issues a GET to the specified URL."
    monkeypatch.setattr(api_cards.shutil, "which", lambda name: None)
    go = 'package main\n\nimport "net/http"\n\nfunc main() { http.Get("x") }\n'
    assert api_card(tmp_path, "main.go", None, go, ApiCache()) == ""


def test_a_name_missing_from_a_large_package_asks_for_a_search_not_its_first_members():
    """Live 2026-10-23: "cv2.CascadeClassifier: DOES NOT EXIST in cv2 5.0.0.93 (members: ACCESS_FAST, ...)" and the
    small model then guessed four scripts in a row; OpenCV 5 moved it out (FaceDetectorYN is the installed way)."""
    from engine.coding.assist.api.model import ApiInfo
    from engine.coding.assist.api.render import render_line

    members = [f"ACCESS_{n}" for n in range(40)]
    big = ApiInfo(name="cv2.CascadeClassifier", language="python", status="missing", package="cv2",
                  version="5.0.0.93", parent="cv2", missing="CascadeClassifier", members=members)
    line = render_line(big)
    assert 'search "cv2 5.0.0.93 CascadeClassifier" with web_search' in line and "ACCESS_" not in line
    small = ApiInfo(name="tiny.fetch", language="python", status="missing", package="tiny", version="1.0",
                    parent="tiny", missing="fetch", members=["get", "post"])
    assert "members: get, post" in render_line(small) and "web_search" not in render_line(small)
