"""The mermaid kind: the page (vendored Mermaid, the diagram island), validation, exports (svg through a browser)."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from xml.etree import ElementTree

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import mermaid, vendored

FLOW = "flowchart LR\n  A[Start] --> B{Ok?}\n  B -->|yes| C[Done]\n"


def test_validate():
    assert mermaid.validate({"diagram.mmd": FLOW}) == []
    assert "diagram.mmd" in mermaid.validate({"index.html": "x"})[0]
    assert "empty" in mermaid.validate({"diagram.mmd": "  \n"})[0]


def test_render_ships_mermaid_and_the_diagram(parse_html):
    files = kinds.render("mermaid", {"diagram.mmd": FLOW}, title="Flow")
    built = {path for path in files if path.startswith("_build/")}           # the source editor's data
    assert [path.split(".")[0] for path in built] == ["_build/mermaid-data"]
    own = sorted(path for path in files if path.startswith("_vendor/carlegid-mermaid."))      # its kind code
    edit = [path for path in files if path.startswith("_vendor/carlegid-mermaid-edit.")]      # the shared editor
    assert set(files) - built == {"index.html", "diagram.mmd", "_vendor/mermaid.min.js", vendored.path_of("codemirror"),
                                  *own, *edit} and len(own) == 2 and len(edit) == 1
    assert files["_vendor/mermaid.min.js"] == vendored.data("mermaid")
    page = parse_html(files["index.html"])
    assert [found.get("src") for name, found in page.tags if name == "script" and found.get("src")] == \
        ["_vendor/mermaid.min.js", next(path for path in own if path.endswith(".js"))]
    island = json.loads(next(text for text in page.scripts if '"export"' in text))
    assert island == {"code": FLOW, "export": False}
    assert page.count("div", id="diagram") == 1 and page.count("button", **{"data-action": "svg"}) == 1


def test_exports_without_a_browser(monkeypatch):
    assert kinds.export("mermaid", "mmd", {"diagram.mmd": FLOW}).content == FLOW.encode()
    page = kinds.export("mermaid", "html", {"diagram.mmd": FLOW}, "Flow")
    assert page.ok and b'src="_vendor/' not in page.content
    monkeypatch.setattr(mermaid, "_find_browser", lambda: None)
    answer = kinds.export("mermaid", "svg", {"diagram.mmd": FLOW})
    assert not answer.ok and "Chrome" in answer.message and "SVG button" in answer.message


def test_svg_export_reads_the_drawing_the_page_left(monkeypatch):
    monkeypatch.setattr(mermaid, "_find_browser", lambda: "/usr/bin/chrome")
    drawn = '<svg xmlns="http://www.w3.org/2000/svg"><text>A</text></svg>'
    seen = {}

    def runner(command, **options):
        seen["command"] = command
        dom = f'<div id="carlegid-svg-out" data-svg="{base64.b64encode(drawn.encode()).decode()}"></div>'
        return subprocess.CompletedProcess(command, 0, stdout=dom, stderr="")
    answer = mermaid._svg({"diagram.mmd": FLOW}, "Flow", runner=runner)
    assert answer.ok and answer.content == drawn.encode() and answer.filename == "Flow.svg"
    assert "--dump-dom" in seen["command"] and "--proxy-server=127.0.0.1:9" in seen["command"]
    failed = mermaid._svg({"diagram.mmd": FLOW}, "Flow", runner=lambda command, **options:
                          subprocess.CompletedProcess(command, 0, stdout="<html></html>", stderr=""))
    assert not failed.ok and "could not draw" in failed.message


def _browser():
    from engine.tools.web.headless_browser import find_browser
    return find_browser()


@pytest.mark.skipif(shutil.which("google-chrome") is None and shutil.which("chromium") is None,
                    reason="no headless Chrome / Chromium")
def test_svg_export_with_the_real_browser():
    if not _browser():
        pytest.skip("no headless browser")
    answer = kinds.export("mermaid", "svg", {"diagram.mmd": FLOW}, "Flow")
    assert answer.ok, answer.message
    root = ElementTree.fromstring(answer.content)           # well-formed XML
    assert root.tag.endswith("svg") and "Start" in answer.content.decode()
    assert not kinds.export("mermaid", "svg", {"diagram.mmd": "flowchart LR\n  A[Start --> "}).ok
