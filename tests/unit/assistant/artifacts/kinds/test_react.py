"""The react kind: validation (entry, imports offline only, default export), the page, exports, the runner."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import kind_code, react, react_compile, vendored
from engine.assistant.artifacts.kinds.base import ASSETS

APP = """import React, { useState as useS } from "react";
import { createRoot } from 'react-dom/client';
import * as Dom from "react-dom";
// import Chart from "recharts";   a comment is not an import
export default function App() {
  const [n, setN] = useS(0);
  return <button onClick={() => setN(n + 1)}>Clicked {n} times</button>;
}
"""


def test_imported_modules_reads_every_import_form():
    code = APP + 'export { a } from "./a";\nexport * from "b";\nconst c = require("c");\nimport "./style.css";\n' \
                 'const d = import("d");\nimport type { T } from "t";\n'
    assert react.imported_modules(code) == ["react", "react-dom/client", "react-dom", "./a", "b", "c", "./style.css",
                                            "d", "t"]


def test_validate_accepts_react_imports_and_refuses_others():
    assert react.validate({"App.jsx": APP}) == []
    problems = react.validate({"App.jsx": APP + 'import axios from "axios";\n'})
    assert len(problems) == 1 and '"axios"' in problems[0] and "offline" in problems[0]
    assert "lucide-react" in problems[0] and "recharts" in problems[0]               # the list of what is there
    assert react.validate({"App.jsx": APP + 'import { Camera } from "lucide-react";\n'}) == []
    assert "App.jsx" in react.validate({"index.html": "<p>"})[0]
    assert "only one" in react.validate({"App.jsx": APP, "App.tsx": APP})[0]
    assert "default export" in react.validate({"App.jsx": "const x = 1;"})[0]
    assert react.validate({"App.tsx": "const App = () => <p/>;"}) == []      # a component named App is enough


@pytest.fixture
def no_node(monkeypatch):
    """The machine has no Node.js: the page compiles the component with Babel, as before."""
    monkeypatch.setenv(react_compile.NODE_ENV, "off")


def test_render_ships_the_libraries_and_the_component(parse_html, no_node):
    files = kinds.render("react", {"App.jsx": APP, "_vendor/babel.min.js": b"old"}, title="Counter")
    assert set(files) == {"index.html", "App.jsx", *vendored.files(*react.LIBRARIES), *kind_code.files(react.page_code())}
    assert files["_vendor/babel.min.js"] == vendored.data("babel")          # a stale copy is replaced
    html = files["index.html"].decode("utf-8")
    page = parse_html(html)
    sources = [found.get("src") for name, found in page.tags if name == "script" and found.get("src")]
    assert sources == ["_vendor/react.production.min.js", "_vendor/react-dom.production.min.js",
                       "_vendor/babel.min.js", react.page_code().script[0]]         # the runtime: shared kind code
    island = json.loads(next(text for text in page.scripts if '"path"' in text and '"code"' in text))
    assert island["path"] == "App.jsx" and island["code"] == APP
    assert island["modules"]["react-dom/client"] == "ReactDOM"
    assert "</script" not in json.dumps(island) or "\\u003c/script" in html
    assert page.count("div", id="root") == 1 and page.count("pre", id="carlegid-error") == 1
    assert "<title>Counter</title>" in html


def test_a_closing_script_tag_in_the_component_cannot_break_out():
    code = 'export default function App() { return <p>{"</script><script>alert(1)</script>"}</p>; }'
    html = kinds.render("react", {"App.jsx": code})["index.html"].decode("utf-8")
    assert "</script><script>alert(1)" not in html


def test_exports(no_node):
    jsx = kinds.export("react", "jsx", {"App.jsx": APP}, "Counter")
    assert jsx.ok and jsx.content == APP.encode() and jsx.filename == "Counter.jsx"
    page = kinds.export("react", "html", {"App.jsx": APP}, "Counter")
    assert page.ok and b'src="_vendor/' not in page.content and b"@license React" in page.content


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_runner_transpiles_and_loads_a_component_in_node(tmp_path):
    script = tmp_path / "run.cjs"
    script.write_text("""
const [babelPath, reactPath, runnerPath, source, path] = process.argv.slice(2);
const Babel = require(babelPath), React = require(reactPath), runner = require(runnerPath);
const code = runner.compile(Babel, source, path);
const mod = { exports: {} };
new Function("require", "module", "exports", "React", "ReactDOM", code)(
  runner.requireFrom({ React, ReactDOM: {} }), mod, mod.exports, React, {});
const App = runner.component(mod.exports);
const element = App({ label: "x" });
let unknown = "";
try { runner.requireFrom({})("lodash"); } catch (error) { unknown = error.message; }
console.log(JSON.stringify({ type: element.type, cls: element.props.className, child: element.props.children.type,
  unknown }));
""", encoding="utf-8")
    source = ('import React from "react";\ntype P = { label: string };\n'
              'export default function App({ label }: P) { return <div className="box"><b>{label}</b></div>; }\n')
    done = subprocess.run(["node", str(script), str(vendored.VENDOR / "babel.min.js"),
                           str(vendored.VENDOR / "react.production.min.js"), str(ASSETS / "react.js"), source,
                           "App.tsx"], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["type"] == "div" and result["cls"] == "box" and result["child"] == "b"
    assert "available offline: react" in result["unknown"]
