"""
A React AppliCE split over several files (react_modules.py): relative imports resolved once on the server, every file
compiled in one node run, only the files reached shipped, .css imports put in the page; and the page itself in
headless Chrome, offline, compiled at publish and compiled in the page.
"""

from __future__ import annotations

import json
import re

import pytest

from engine.assistant.artifacts.kinds import react, react_compile, react_modules

APP = """import React, { useState } from "react";
import Counter from "./components/Counter";
import { label } from "./lib/text.js";
import "./styles.css";
export default function App() {
  const [n, setN] = useState(2);
  return <main><h1 id="title">{label(n)}</h1><Counter value={n} onAdd={() => setN(n + 1)} /></main>;
}
"""
COUNTER = """import React from "react";
import { double } from "../lib/text";
export default function Counter({ value, onAdd }) {
  return <button id="add" onClick={onAdd}>double {double(value)}</button>;
}
"""
TEXT = """export const label = (n) => `count ${n}`;
export function double(n) { return n * 2; }
"""
CSS = "#title { letter-spacing: 3px; }\n"
SOURCE = {"App.jsx": APP, "components/Counter.jsx": COUNTER, "lib/text.js": TEXT, "styles.css": CSS,
          "notes/unused.jsx": "export default () => <p>never shipped</p>;"}
NODE = react_compile.node_program() is not None


def test_relative_imports_resolve_with_or_without_extension_and_to_an_index_file():
    source = {"App.jsx": "", "a.tsx": "", "b/index.js": "", "c.css": ""}
    assert react_modules.resolve("App.jsx", "./a", source) == "a.tsx"
    assert react_modules.resolve("App.jsx", "./b", source) == "b/index.js"
    assert react_modules.resolve("App.jsx", "./c.css", source) == "c.css"
    assert react_modules.resolve("b/index.js", "../a.tsx", source) == "a.tsx"
    assert react_modules.resolve("App.jsx", "../outside", source) is None
    assert react_modules.resolve("App.jsx", "./missing", source) is None


def test_the_graph_holds_only_the_files_reached_and_every_outside_module_once():
    found = react_modules.graph(SOURCE, "App.jsx")
    assert found.order == ["App.jsx", "components/Counter.jsx", "lib/text.js"]
    assert found.styles == ["styles.css"]
    assert found.outside == ["react"]
    assert found.links["components/Counter.jsx"] == {"../lib/text": "lib/text.js"}
    assert found.problems == []


def test_an_import_cycle_is_followed_once():
    source = {"App.jsx": 'import a from "./a"; export default () => null;', "a.js": 'import b from "./App"; export default 1;'}
    assert react_modules.graph(source, "App.jsx").order == ["App.jsx", "a.js"]


def test_a_missing_file_is_named_with_the_files_there_are():
    problems = react.validate({"App.jsx": 'import X from "./components/Chart";\nexport default () => <X/>;',
                               "components/Charts.jsx": "export default () => null;"})
    assert any('App.jsx imports "./components/Chart": no such file' in p and "components/Charts.jsx" in p
               for p in problems)


def test_a_library_that_is_not_offline_is_refused_in_any_file():
    problems = react.validate({"App.jsx": 'import A from "./A";\nexport default () => <A/>;',
                               "A.jsx": 'import moment from "moment";\nexport default () => null;'})
    assert any(p.startswith('A.jsx imports "moment"') for p in problems)


def test_too_many_files_are_refused():
    source = {"App.jsx": "".join(f'import m{i} from "./m{i}";\n' for i in range(45)) + "export default () => null;"}
    source.update({f"m{i}.js": "export default 1;" for i in range(45)})
    assert any("more than 40 component files" in p for p in react.validate(source))


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_a_syntax_error_in_another_file_names_that_file_and_line():
    problems = react.validate({"App.jsx": 'import A from "./A";\nexport default () => <A/>;',
                               "A.jsx": "export default () => <p>;"})
    assert any(p.startswith("A.jsx line 1") for p in problems)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_every_file_is_compiled_in_one_node_run(monkeypatch):
    calls = []
    real = react_compile._run
    monkeypatch.setattr(react_compile, "_run", lambda node, items: calls.append(len(items)) or real(node, items))
    react_compile._cache.clear()
    assert react.validate(SOURCE) == []
    assert calls == [3]
    react.render(SOURCE, "Files")                      # validate's results are cached: no second run
    assert calls == [3]


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_the_version_ships_the_compiled_files_reached_and_their_links():
    files = react.render(SOURCE, "Files")
    built = sorted(path for path in files if path.startswith("_build/mod."))
    assert len(built) == 2
    assert b'["components/Counter.jsx"]' in b"".join(files[path] for path in built)
    html = files["index.html"].decode("utf-8")
    assert "letter-spacing: 3px" in html and "never shipped" not in html
    island = json.loads(re.search(r'id="carlegid-source"[^>]*>(.*?)</script>', html, re.S).group(1))
    assert island["compiled"] is True and "files" not in island
    assert island["links"]["App.jsx"]["./components/Counter"] == "components/Counter.jsx"
    assert "notes/unused.jsx" in files                 # kept with the version, not shipped to the page


def test_without_node_the_page_gets_the_other_files_to_compile(monkeypatch):
    monkeypatch.setattr(react_compile, "node_program", lambda: None)
    html = react.render(SOURCE, "Files")["index.html"].decode("utf-8")
    island = json.loads(re.search(r'id="carlegid-source"[^>]*>(.*?)</script>', html, re.S).group(1))
    assert set(island["files"]) == {"components/Counter.jsx", "lib/text.js"}
    assert '<script src="_build/mod.' not in html


@pytest.mark.parametrize("node", [True, False], ids=["compiled-at-publish", "compiled-in-the-page"])
def test_the_multi_file_page_runs_offline_in_chrome(tmp_path, monkeypatch, node):
    playwright = pytest.importorskip("playwright.sync_api")
    from tests.unit.assistant.artifacts.kinds.page_driver import browser, render
    if node and not NODE:
        pytest.skip("node is not installed")
    if not node:
        monkeypatch.setattr(react_compile, "node_program", lambda: None)
    index = render(tmp_path / "page", "react", SOURCE, "Files")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 900, "height": 600})
            page = context.new_page()
            errors, outside = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda r: None if r.url.startswith(("file:", "data:", "blob:", "about:")) else outside.append(r.url))
            context.route(re.compile(r"^(?!file:|data:|blob:|about:)"), lambda route: route.abort())
            page.goto(index.as_uri())
            page.wait_for_selector("#add")
            assert page.text_content("#title") == "count 2" and page.text_content("#add") == "double 4"
            page.click("#add")
            assert page.text_content("#title") == "count 3" and page.text_content("#add") == "double 6"
            assert page.evaluate("getComputedStyle(document.getElementById('title')).letterSpacing") == "3px"
            assert errors == [] and outside == []
        finally:
            chrome.close()
