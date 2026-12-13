"""
Targeted edits of the one-source kinds (docs/ARTIFACTS.md §6 "Targeted edits"):
  - an `edits` old text is placed exactly, else whitespace-tolerantly (indentation, wrapped spaces, blank lines) but
    ONLY on a unique block; an ambiguous one is refused with the lines of its candidates, never guessed;
  - ops on ONE element of a page / SVG (selector), ONE function / component / class of a react or code artifact,
    ONE node or edge line of a Mermaid diagram; the text outside the target is byte for byte the same;
  - the tool result says what changed (lines, bytes) and edits / ops are based on the version they were applied to.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.edits import Problem, anchored, change_report, code_ops, html_ops, mermaid_ops
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.framework.base import ToolContext

PAGE = """<!doctype html>
<html>
  <body>
    <header id="top">
      <h1>Shop</h1>
    </header>
    <ul class="items">
      <li class="item">Milk</li>
      <li class="item">Bread</li>
    </ul>
    <footer id="end"><p>bye</p></footer>
    <script>
      const s = "<div id='fake'></div>";
    </script>
  </body>
</html>
"""

APP = """import { useState } from "react";

function Card({ title }) {
  return (
    <div className="card">
      <h2>{title}</h2>
    </div>
  );
}

const Badge = ({ n }) => <span>{n}</span>;

export default function App() {
  const [n, setN] = useState(0);
  return <Card title={"Hi " + n} />;
}
"""


# --------------------------------------------------------------------------- anchored placement

def test_exact_then_trimmed_placement():
    assert anchored.place("a\nb\nc\n", "b", "B") == ("a\nB\nc\n", anchored.EXACT)
    assert anchored.place("a\nb\nc\n", "  b  ", "B") == ("a\nB\nc\n", anchored.TRIMMED)


def test_indentation_tolerant_block_takes_the_files_indentation():
    text = "def f():\n    if x:\n        return 1\n    return 2\n"
    placed, how = anchored.place(text, "if x:\n    return 1", "if x:\n    return 10")
    assert how == anchored.INDENTATION
    assert placed == "def f():\n    if x:\n        return 10\n    return 2\n"


def test_spacing_tolerant_wrapped_attributes_and_blank_lines():
    text = '<div>\n  <button class="go"\n          id="b1">Go</button>\n\n  <p>x</p>\n</div>\n'
    placed, how = anchored.place(text, '<button class="go" id="b1">Go</button>', '<button id="b1">Run</button>')
    assert how == anchored.SPACING
    assert placed == '<div>\n  <button id="b1">Run</button>\n\n  <p>x</p>\n</div>\n'


def test_ambiguity_is_refused_with_the_candidate_lines():
    text = "<li>x</li>\n<p/>\n<li>x</li>\n"
    with pytest.raises(Problem) as exact:
        anchored.place(text, "<li>x</li>", "<li>y</li>", "edit 1", "index.html")
    assert "found 2 times in index.html (lines 1, 3)" in str(exact.value) and "nothing was guessed" in str(exact.value)
    tolerant = "  if a:\n    go()\nx\n      if a:\n        go()\n"
    with pytest.raises(Problem) as loose:
        anchored.place(tolerant, "if a:\n  go()", "if b:\n  go()")
    assert "matches 2 places" in str(loose.value) and "lines 1, 4" in str(loose.value)


def test_a_miss_names_the_nearest_line():
    with pytest.raises(Problem) as missing:
        anchored.place("alpha\nbravo charlie\n", "bravo charly", "x", "edit 2", "app.js")
    assert 'edit 2: the old text is not in app.js' in str(missing.value)
    assert 'the nearest line is: "bravo charlie" (line 2)' in str(missing.value)


def test_scope_check_refuses_a_change_outside_the_span():
    assert anchored._within("abcdef", "abXYef", 2, 4)
    assert not anchored._within("abcdef", "zbXYef", 2, 4)
    with pytest.raises(Problem):
        anchored._checked("edit 1", "abcdef", "abXYeZ", 2, 4)


# --------------------------------------------------------------------------- HTML / SVG ops

def _unchanged_outside(before: str, after: str, start_marker: str, end_marker: str) -> None:
    head, tail = before.split(start_marker)[0], before.split(end_marker, 1)[1]
    assert after.startswith(head) and after.endswith(tail)


def test_html_replace_inner_add_delete_by_selector():
    replaced = html_ops.apply(PAGE, [{"op": "replace", "at": "#top", "text": "<header id=\"top\">\n  <h1>Shop 2</h1>\n</header>"}])
    assert '    <header id="top">\n      <h1>Shop 2</h1>\n    </header>' in replaced
    _unchanged_outside(PAGE, replaced, '<header id="top">', "</header>")
    inner = html_ops.apply(PAGE, [{"op": "replace_inner", "at": "footer", "text": "<p>ciao</p>"}])
    assert '<footer id="end"><p>ciao</p></footer>' in inner and inner.replace("ciao", "bye") == PAGE
    added = html_ops.apply(PAGE, [{"op": "add", "at": "ul.items", "text": '<li class="item">Eggs</li>'}])
    assert '      <li class="item">Bread</li>\n      <li class="item">Eggs</li>\n    </ul>' in added
    before = html_ops.apply(PAGE, [{"op": "add", "at": "#end", "where": "before", "text": "<hr>"}])
    assert "    <hr>\n    <footer" in before
    deleted = html_ops.apply(PAGE, [{"op": "delete", "at": "footer"}])
    assert "footer" not in deleted and deleted.count("\n") == PAGE.count("\n") - 1


def test_html_selector_must_name_one_closed_element():
    with pytest.raises(Problem) as several:
        html_ops.apply(PAGE, [{"op": "delete", "at": "li.item"}])
    assert "matches 2 elements (lines 8, 9)" in str(several.value)
    with pytest.raises(Problem) as none:
        html_ops.apply(PAGE, [{"op": "delete", "at": "#fake"}])          # inside a script: not an element
    assert "no element matches '#fake'" in str(none.value) and "top, end" in str(none.value)
    with pytest.raises(Problem) as unclosed:
        html_ops.apply("<ul><li>a<li>b</ul>", [{"op": "replace", "at": "li", "text": "x"}])
    assert "matches 2" in str(unclosed.value)
    with pytest.raises(Problem) as open_tag:
        html_ops.apply("<div><p id='a'>text</div>", [{"op": "replace", "at": "#a", "text": "x"}])
    assert "has no closing tag" in str(open_tag.value)


def test_html_descendant_selector_and_bare_id():
    found = html_ops.elements(PAGE)
    assert len(html_ops.select(found, "ul li")) == 2 and len(html_ops.select(found, "top")) == 1
    svg = '<svg viewBox="0 0 10 10">\n  <rect id="bg" width="10" height="10"/>\n  <circle id="dot" r="2"/>\n</svg>\n'
    changed = html_ops.apply(svg, [{"op": "replace", "at": "#dot", "text": '<circle id="dot" r="4"/>'}])
    assert changed == svg.replace('r="2"', 'r="4"')


# --------------------------------------------------------------------------- React / code ops

def test_react_component_replace_delete_add():
    replaced = code_ops.apply(APP, [{"op": "replace", "at": "Card component",
                                     "text": "function Card({ title }) {\n  return <h3>{title}</h3>;\n}"}], "App.jsx")
    assert "function Card({ title }) {\n  return <h3>{title}</h3>;\n}\n\nconst Badge" in replaced
    assert replaced.endswith(APP.split("const Badge")[1]) and replaced.startswith(APP.split("function Card")[0])
    one_line = code_ops.apply(APP, [{"op": "delete", "at": "Badge"}], "App.jsx")
    assert "Badge" not in one_line and "\n\n\n" not in one_line
    added = code_ops.apply(APP, [{"op": "add", "at": "Card", "text": "function Note() {\n  return null;\n}"}], "App.jsx")
    assert "  );\n}\n\nfunction Note() {\n  return null;\n}\n\nconst Badge" in added


def test_code_ops_refuse_unknown_ambiguous_and_unbalanced():
    with pytest.raises(Problem) as missing:
        code_ops.apply(APP, [{"op": "delete", "at": "Footer"}], "App.jsx")
    assert "no function, component or class named Footer" in str(missing.value) and "Card" in str(missing.value)
    twice = "function A() {\n}\nfunction A() {\n}\n"
    with pytest.raises(Problem) as several:
        code_ops.apply(twice, [{"op": "delete", "at": "A"}], "x.js")
    assert "defined 2 times (lines 1, 3)" in str(several.value)
    broken = "function B() {\n  if (x) {\n}\nconst y = 1;\n"
    with pytest.raises(Problem) as unclear:
        code_ops.apply(broken, [{"op": "delete", "at": "B"}], "x.js")
    assert "cannot be told safely" in str(unclear.value)


def test_python_function_with_decorator():
    text = "import x\n\n@cache\ndef f(a):\n    return a\n\n\ndef g():\n    return 2\n"
    changed = code_ops.apply(text, [{"op": "replace", "at": "def f", "text": "def f(a):\n    return a * 2"}], "snippet.py")
    assert changed == "import x\n\ndef f(a):\n    return a * 2\n\n\ndef g():\n    return 2\n"


# --------------------------------------------------------------------------- Mermaid ops

DIAGRAM = "flowchart TD\n    A[Start] --> B{Ok?}\n    B -->|yes| C[Done]\n    B -->|no| D[Retry]\n    D --> A\n"


def test_mermaid_node_edge_and_label_targets():
    edge = mermaid_ops.apply(DIAGRAM, [{"op": "replace", "at": "B --> D", "text": "B -->|no| E[Stop]"}])
    assert "    B -->|no| E[Stop]\n" in edge and "B -->|yes| C[Done]" in edge
    renamed = mermaid_ops.apply(DIAGRAM, [{"op": "replace", "at": "C", "text": "B -->|yes| C[Finished]"}])
    assert "C[Finished]" in renamed and renamed.count("\n") == DIAGRAM.count("\n")
    by_label = mermaid_ops.apply(DIAGRAM, [{"op": "add", "at": "Retry", "text": "D --> E[Log]"}])
    assert "    B -->|no| D[Retry]\n    D --> E[Log]\n" in by_label
    gone = mermaid_ops.apply(DIAGRAM, [{"op": "delete", "at": "D"}])
    assert gone == "flowchart TD\n    A[Start] --> B{Ok?}\n    B -->|yes| C[Done]\n"
    appended = mermaid_ops.apply(DIAGRAM, [{"op": "add", "text": "C --> E"}])
    assert appended.endswith("    D --> A\n    C --> E\n")


def test_mermaid_ambiguity_is_refused():
    with pytest.raises(Problem) as several:
        mermaid_ops.apply("graph LR\n  A[x] --> B\n  A[y] --> C\n", [{"op": "replace", "at": "A", "text": "x"}])
    assert "node A is on 2 lines (2, 3)" in str(several.value)
    twice = "graph LR\n  A --> B\n  A --> B\n"
    with pytest.raises(Problem) as edges:
        mermaid_ops.apply(twice, [{"op": "delete", "at": "A --> B"}])
    assert "2 lines link A to B (lines 2, 3)" in str(edges.value)


# --------------------------------------------------------------------------- the change report

def test_change_report_names_lines_and_bytes():
    before = "".join(f"line {n}\n" for n in range(1, 101))
    after = before.replace("line 12\n", "line twelve\nline 12b\n").replace("line 40\n", "")
    line = change_report.describe("index.html", before, after)
    assert line.startswith("index.html: lines 12-13, after 40 changed (+2 -2 lines)")
    assert "the other 98 lines are as they were" in line and "bytes" in line
    assert change_report.describe("a", "x", "x") == "a: unchanged"
    assert change_report.report({"a.js": "x\n"}, [{"path": "a.js", "content": None}, {"path": "b.js", "content": "1\n2\n"}]) == [
        "a.js: removed", "b.js: new file, 2 lines"]


# --------------------------------------------------------------------------- the tool

@pytest.fixture()
def svc(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    yield SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def run(svc, arguments):
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c" * 32, model_name="m", services=svc, emit=emit, user_id="u1")
    return asyncio.run(ArtifactPublishTool().run(arguments, context))


def source(svc, artifact_id, path):
    from engine.assistant.artifacts.service import artifact_service
    return artifact_service(svc).read(artifact_id, "u1", path=path)["content"]


def test_the_tool_applies_a_page_op_and_reports_what_changed(svc):
    made = run(svc, {"kind": "page", "title": "Shop", "content": PAGE})
    assert made.ok, made.output
    artifact_id = made.cards[0]["id"]
    done = run(svc, {"artifact_id": artifact_id, "ops": [{"op": "replace_inner", "at": "h1", "text": "Shop!"}]})
    assert done.ok, done.output
    assert source(svc, artifact_id, "index.html") == PAGE.replace("<h1>Shop</h1>", "<h1>Shop!</h1>")
    assert "What changed: index.html: lines 5 changed (+1 -1 lines)" in done.output
    tolerant = run(svc, {"artifact_id": artifact_id, "edits": [{"old": "<li class=\"item\">Milk</li>\n<li class=\"item\">Bread</li>",
                                                                "new": "<li class=\"item\">Milk</li>\n<li class=\"item\">Rice</li>"}]})
    assert tolerant.ok, tolerant.output
    assert '      <li class="item">Milk</li>\n      <li class="item">Rice</li>\n' in source(svc, artifact_id, "index.html")
    ambiguous = run(svc, {"artifact_id": artifact_id, "edits": [{"old": "</li>", "new": "</li><!-- x -->"}]})
    assert not ambiguous.ok and "found 2 times in index.html (lines 8, 9)" in ambiguous.output


def test_edits_on_a_stale_base_are_based_on_the_version_read(svc):
    made = run(svc, {"kind": "react", "title": "App", "content": APP})
    artifact_id = made.cards[0]["id"]
    assert run(svc, {"artifact_id": artifact_id, "edits": [{"old": "useState(0)", "new": "useState(1)"}]}).ok
    stale = run(svc, {"artifact_id": artifact_id, "base_version": 1,
                      "ops": [{"op": "replace", "at": "Badge", "text": "const Badge = ({ n }) => <b>{n}</b>;"}]})
    assert stale.ok, stale.output
    text = source(svc, artifact_id, "App.jsx")
    assert "useState(1)" in text and "<b>{n}</b>" in text
