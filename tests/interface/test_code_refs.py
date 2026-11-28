"""
Clickable code references of the answers (interface/js/utils/code_refs.js), run in node with a minimal fake DOM:
  - which inline code spans are file references (`a.py:3`, `src/x/y.ts:10-20`, `README.md`) and which are not
    (`foo`, `http://a.b/c.py`, `x = 1`, `os.path`, `../a.py`);
  - in a chat with a project folder they become "code-ref" buttons (text only, never innerHTML); a click fetches the
    excerpt through the engine client and opens it in the canvas titled "y.ts:10-20" with the lines to highlight;
    a refusal (404 / 403) is the toast "File not found in the project";
  - without a project folder, or for a network user, the spans stay plain text; code blocks are never touched;
  - the canvas draws the band behind the referenced lines and its other callers are unchanged.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[2] / "interface" / "js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

FAKE_DOM = """
class FakeNode {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.className = "";
    this._text = ""; this.parentNode = null; this.hidden = false; this.styles = {}; this.dataset = {};
    this.style = { setProperty: (name, value) => { this.styles[name] = value; } }; }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  replaceWith(node) { const siblings = this.parentNode.children; node.parentNode = this.parentNode;
    siblings[siblings.indexOf(this)] = node; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((n) => n !== this); }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(name, handler) { (this.listeners[name] ||= []).push(handler); }
  click() { return Promise.all((this.listeners.click || []).map((handler) => handler({ preventDefault() {} }))); }
  focus() {}
  get firstChild() { return this.children[0] || null; }
  removeChild(node) { this.children = this.children.filter((n) => n !== node); }
  get classList() { const self = this; return { add(c) { self.className += ` ${c}`; }, remove() {}, toggle() {},
    contains: (c) => self.className.split(" ").includes(c) }; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((n) => n.textContent).join(""); }
  set innerHTML(value) { this._html = String(value); this.firstElementChild = new FakeNode("svg"); }
  matches(selector) { return selector.split(",").map((s) => s.trim()).some((s) => s.startsWith(".")
    ? this.className.split(" ").includes(s.slice(1)) : this.tagName === s); }
  closest(selector) { let node = this; while (node) { if (node.matches?.(selector)) return node; node = node.parentNode; }
    return null; }
  querySelectorAll(selector) { return walk(this).slice(1).filter((n) => n.matches(selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
globalThis.Node = FakeNode;
globalThis.window = { marked: { setOptions() {} }, DOMPurify: () => ({ addHook() {}, sanitize: (html) => html }),
  innerWidth: 1200 };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.document = { createElement: (tag) => new FakeNode(tag), createTextNode: (text) => { const n = new FakeNode("#text");
  n._text = String(text); return n; }, getElementById: () => null, documentElement: {}, querySelectorAll: () => [] };
function walk(node, out = []) { out.push(node); node.children.forEach((child) => walk(child, out)); return out; }
const byClass = (root, name) => walk(root).filter((n) => n.className.split(" ").includes(name));
function code(text, parent) { const node = new FakeNode("code"); node._text = text; parent.append(node); return node; }
"""


def run_node(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", (FAKE_DOM + script).replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_reference_detection_positives_and_negatives():
    out = run_node("""
const { parseCodeRef } = await import("__JS__/utils/code_refs.js");
const texts = ["a.py:3", "src/x/y.ts:10-20", "README.md", "./engine/app.py:7", "pkg/@scope/mod+x.js", "notes.txt:2-1",
  "foo", "http://a.b/c.py", "x = 1", "os.path", "self.run", "../a.py", "src/../a.py", "a.py:0", "a.py:", ".env",
  "https://x.y/z.md:3", "a b.py", "C:\\\\x\\\\y.py", "1.5", "e.g."];
console.log(JSON.stringify(Object.fromEntries(texts.map((text) => [text, parseCodeRef(text)]))));
""")
    assert out["a.py:3"] == {"path": "a.py", "line": 3, "end": None, "label": "a.py:3"}
    assert out["src/x/y.ts:10-20"] == {"path": "src/x/y.ts", "line": 10, "end": 20, "label": "y.ts:10-20"}
    assert out["README.md"] == {"path": "README.md", "line": None, "end": None, "label": "README.md"}
    assert out["./engine/app.py:7"]["path"] == "engine/app.py"
    assert out["pkg/@scope/mod+x.js"]["path"] == "pkg/@scope/mod+x.js"
    assert out["notes.txt:2-1"] == {"path": "notes.txt", "line": 2, "end": None, "label": "notes.txt:2"}
    for text in ("foo", "http://a.b/c.py", "x = 1", "os.path", "self.run", "../a.py", "src/../a.py", "a.py:0", "a.py:",
                 ".env", "https://x.y/z.md:3", "a b.py", "C:\\x\\y.py", "1.5", "e.g."):
        assert out[text] is None, text


@needs_node
def test_spans_become_links_and_a_click_opens_the_excerpt_in_the_canvas():
    out = run_node("""
const { codeRefOpener, linkCodeRefs, setCodeRefHandler } = await import("__JS__/utils/code_refs.js");
const calls = [], opened = [], toasts = [];
let chat = { id: "c1", code_folder: "/home/u/proj" };
let owner = true;
const client = { async codeExcerpt(id, path, line, end) {
  calls.push([id, path, line, end]);
  if (path === "gone.py") { const error = new Error("File not found in the project"); error.status = 404; throw error; }
  if (path === "big.py") { const error = new Error("File too large"); error.status = 413; throw error; }
  return { path, start: 1, end: 30, line: line || 0, line_end: end || line || 0, language: "typescript", text: "x\\n",
           total_lines: 30 }; } };
setCodeRefHandler(codeRefOpener({ client, canvas: { open: (...args) => opened.push(args) }, toast: (t) => toasts.push(t),
  chat: () => chat, owner: () => owner }));
const answer = new FakeNode("div");
const pre = new FakeNode("pre"); answer.append(pre); code("src/x/y.ts:10-20", pre);      // a code block: untouched
const paragraph = new FakeNode("p"); answer.append(paragraph);
code("src/x/y.ts:10-20", paragraph); code("x = 1", paragraph); code("gone.py:4", paragraph); code("big.py", paragraph);
const evil = code("<img src=x onerror=alert(1)>.py:1", paragraph);
linkCodeRefs(answer);
const buttons = byClass(answer, "code-ref");
await buttons[0].click();
await buttons[1].click();
await buttons[2].click();
linkCodeRefs(answer);                                         // a second pass (streaming) adds nothing
const again = byClass(answer, "code-ref").length;
// No project folder, or a network user: plain text
chat = { id: "c2", code_folder: null };
const plain = new FakeNode("div"); code("a.py:3", plain); linkCodeRefs(plain);
chat = { id: "c3", code_folder: "/p" }; owner = false;
const network = new FakeNode("div"); code("a.py:3", network); linkCodeRefs(network);
console.log(JSON.stringify({
  count: buttons.length, again, texts: buttons.map((b) => b.textContent), tags: buttons.map((b) => b.tagName),
  preKept: pre.children[0].tagName, evilKept: paragraph.children.includes(evil),
  html: walk(answer).filter((n) => n._html !== undefined).length,
  calls, opened, toasts, plain: byClass(plain, "code-ref").length, network: byClass(network, "code-ref").length,
}));
""")
    assert out["count"] == 3 and out["again"] == 3
    assert out["texts"] == ["src/x/y.ts:10-20", "gone.py:4", "big.py"] and set(out["tags"]) == {"button"}
    assert out["preKept"] == "code" and out["evilKept"] is True and out["html"] == 0
    assert out["calls"] == [["c1", "src/x/y.ts", 10, 20], ["c1", "gone.py", 4, None], ["c1", "big.py", None, None]]
    assert out["opened"] == [["x\n", "typescript", {"title": "y.ts:10-20", "firstLine": 1, "totalLines": 30,
                                                    "focus": [10, 20]}]]
    assert out["toasts"] == ["File not found in the project", "File too large"]
    assert out["plain"] == 0 and out["network"] == 0


@needs_node
def test_canvas_marks_the_referenced_lines_and_keeps_plain_tabs():
    out = run_node("""
globalThis.document.getElementById = (() => { const root = new FakeNode("aside"); return () => root; })();
const { CodeCanvas } = await import("__JS__/components/code_canvas.js");
const canvas = new CodeCanvas({}, () => {});
canvas.open("def run():\\n    pass\\n", "python");
const plainTitle = canvas.active.title;
const plainMarks = byClass(canvas.root, "canvas-line-mark").length;
canvas.open("a\\nb\\nc\\nd\\n", "python", { title: "app.py:42-43", firstLine: 40, totalLines: 90, focus: [42, 43] });
const mark = byClass(canvas.root, "canvas-line-mark")[0];
const footer = byClass(canvas.root, "canvas-footer")[0].textContent;
canvas.open("a\\nb\\nc\\nd\\n", "python", { title: "app.py:42-43", firstLine: 40, totalLines: 90, focus: [42, 43] });
console.log(JSON.stringify({ plainTitle, plainMarks, tabs: canvas.tabs.length, title: canvas.active.title,
  styles: mark.styles, footer }));
""")
    assert out["plainTitle"] == "run" and out["plainMarks"] == 0
    assert out["tabs"] == 2 and out["title"] == "app.py:42-43"           # reopening the same reference: same tab
    assert out["styles"] == {"--mark-from": "2", "--mark-count": "2"}
    assert "Lines 40-43 of 90" in out["footer"]


@needs_node
@pytest.mark.parametrize("name", ["utils/code_refs.js", "utils/markdown.js", "components/code_canvas.js",
                                  "api/engine_client.js"])
def test_changed_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
