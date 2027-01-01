"""lucide-react with only the imported icons (react_icons.py): the vendored bundle split verbatim, a page that imports
two icons ships a few kilobytes instead of 579 KB, any other use of the library keeps the whole bundle, and an icon
draws the same SVG either way (headless Chrome)."""

from __future__ import annotations

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import react, react_compile, react_icons, vendored
from tests.unit.assistant.artifacts.kinds.page_driver import browser, render

TWO_ICONS = 'import { Sun, Moon } from "lucide-react";\n' \
            'export default function App() { return <p><Sun size={20} /><Moon /></p>; }\n'


def test_the_bundle_splits_into_every_icon_and_export():
    parts = react_icons.split()
    assert len(parts.icons) > 1600 and len(parts.canon) == len(parts.icons)
    listed = vendored.exported("lucide-react")
    assert listed <= set(parts.names) | {"icons"}               # every export the publish check accepts
    whole = vendored.data("lucide-react").decode("utf-8")
    assert all(definition in whole for definition in parts.icons.values())     # verbatim slices
    assert whole.startswith(parts.head)


@pytest.mark.parametrize(("codes", "names"), [
    (['import { Sun, Moon as Night } from "lucide-react";'], {"Sun", "Moon"}),
    (['import { type LucideProps, Camera } from "lucide-react";', 'import type { IconNode } from "lucide-react";'],
     {"Camera"}),
    (['import React from "react";\n// import * as All from "lucide-react";\nimport { X } from "lucide-react";'], {"X"}),
    (['import * as Icons from "lucide-react";'], None),
    (['import { Sun } from "lucide-react";', 'const L = require("lucide-react");'], None),
    (['export { Sun } from "lucide-react";'], None),
    (['import { icons } from "lucide-react";'], None),
    (['import { Sun } from "lucide-react";\nconst s = "made with lucide-react";'], {"Sun"}),
    (['import { Sun } from "lucide-react";\nconst s = <p>"lucide-react"</p>;'], None),
])
def test_only_named_imports_get_the_subset(codes, names):
    found = react_icons.imported_names(codes)
    assert (None if found is None else set(found)) == names


def test_a_page_importing_two_icons_ships_a_few_kilobytes():
    files = kinds.render("react", {"App.jsx": TWO_ICONS})
    assert vendored.path_of("lucide-react") not in files
    icons = [path for path in files if path.startswith("_build/lucide.")]
    assert len(icons) == 1 and len(files[icons[0]]) < 6_000      # the whole bundle: 592,740 bytes
    shipped = sum(len(data) for path, data in files.items() if path != "App.jsx")
    assert shipped < 200_000                                     # React, ReactDOM, the page, the two icons
    html = files["index.html"].decode("utf-8")
    assert f'src="{icons[0]}"' in html and vendored.path_of("lucide-react") not in html
    standalone = kinds.export("react", "html", {"App.jsx": TWO_ICONS}, "Icons")
    assert standalone.ok and b'src="_build/lucide.' not in standalone.content
    assert b'a("sun",' in standalone.content and b'a("camera",' not in standalone.content


def test_the_subset_keeps_the_library_api():
    _, data = react_icons.subset(frozenset({"Sun", "MoonIcon", "LucideCamera", "LucideProps"}))
    code = data.decode("utf-8")
    assert code.startswith("/**\n * @license lucide-react v0.577.0 - ISC")
    for export in ("e.Sun=", "e.MoonIcon=", "e.LucideCamera=", "e.Icon=UN", "e.createLucideIcon=a", "e.icons=XN"):
        assert export in code, export
    assert "LucideProps" not in code and code.endswith("}));\n")


def test_any_other_use_keeps_the_whole_bundle(monkeypatch):
    monkeypatch.setenv(react_compile.NODE_ENV, "off")
    source = {"App.jsx": 'import * as Icons from "lucide-react";\n'
                         'export default function App() { return <Icons.Sun />; }\n'}
    chosen = react.plan(source)
    assert chosen.icons is None and "lucide-react" in chosen.vendored_files
    assert vendored.path_of("lucide-react") in kinds.render("react", source)


DRAWN = """<div id="icons"><Sun size={30} color="red" /><Cam strokeWidth={1} /><LucideHome />
  <MoonIcon className="m" aria-label="moon" /><Made /></div><output id="ready">{Object.keys(icons).length}</output>"""
NAMED = ('import { Sun, Camera as Cam, LucideHome, MoonIcon, createLucideIcon } from "lucide-react";\n'
         'const Made = createLucideIcon("dot", [["circle", { cx: "12", cy: "12", r: "2", key: "d" }]]);\n'
         'const icons = {};\n'
         f'export default function App() {{ return <div>{DRAWN}</div>; }}\n')
WHOLE = ('import * as All from "lucide-react";\n'
         'const { Sun, Camera: Cam, LucideHome, MoonIcon, createLucideIcon } = All;\n'
         'const Made = createLucideIcon("dot", [["circle", { cx: "12", cy: "12", r: "2", key: "d" }]]);\n'
         'const icons = {};\n'
         f'export default function App() {{ return <div>{DRAWN}</div>; }}\n')


def _drawn(tmp_path, name: str, code: str) -> str:
    playwright = pytest.importorskip("playwright.sync_api")
    index = render(tmp_path / name, "react", {"App.jsx": code}, "Icons")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(index.as_uri())
            page.wait_for_selector("#ready", state="attached")
            assert errors == [] and page.evaluate("document.getElementById('carlegid-error').hidden")
            return page.inner_html("#icons")
        finally:
            chrome.close()


def test_an_icon_draws_the_same_svg_from_the_subset(tmp_path):
    """The subset (named imports) and the whole bundle (a namespace import) draw identical SVG, createLucideIcon too."""
    assert react.plan({"App.jsx": NAMED}).icons is not None and react.plan({"App.jsx": WHOLE}).icons is None
    mine, whole = _drawn(tmp_path, "subset", NAMED), _drawn(tmp_path, "whole", WHOLE)
    assert mine == whole and mine.count("<svg") == 5 and 'class="lucide lucide-sun' in mine
