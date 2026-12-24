"""
Code in the chat shown like an agentic IDE shows it (web interface and VS Code webview).

  - pure core (interface/js/utils/code_render.js, the same file as integrations/vscode-carlegid/lib/code_render.js):
    languages from the extension, line diff and hunks, unified diff parsing (edit results, apply_patch), the view of
    each tool, highlighted HTML cut into balanced lines (and nothing but highlight.js spans), ANSI colours, line limits;
  - web tool steps (components/code_view.js + turn_views.js, small fake DOM): write_file as a highlighted file,
    edits as a diff with "+N -M" on the summary line (open when small), the result's real diff replacing the one of
    the arguments, untrusted arguments never inserted as markup, long contents bounded, ANSI outputs as colours,
    the other tools keep their arguments view;
  - answers: the code block being streamed is coloured (no flash when it closes) while that stays cheap.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.interface.test_review_interface import FAKE_DOM, INTERFACE, JS, PROJECT_ROOT, needs_node

CORE = JS / "utils" / "code_render.js"
VSCODE = PROJECT_ROOT / "integrations" / "vscode-carlegid"
HLJS = INTERFACE / "vendor" / "highlight.min.js"

TOUCHED_JS = [CORE, JS / "components" / "code_view.js", JS / "components" / "turn_views.js",
              VSCODE / "lib" / "code_render.js", VSCODE / "media" / "chat.js", VSCODE / "src" / "chat_panel.js"]

# highlight.js as window.hljs, and an innerHTML that keeps the markup (the r11 fake DOM drops it)
DOM_EXTRAS = r"""
const fs = await import("node:fs");
const loadHljs = () => { globalThis.hljs = new Function(fs.readFileSync("__HLJS__", "utf8") + ";return hljs;")(); };
Object.defineProperty(Node.prototype, "innerHTML", {
  set(value) { this.replaceChildren(); this._html = String(value); }, get() { return this._html || ""; },
});
const html = (root) => walk(root).map((n) => n._html || "").join("\n");
const byClass = (root, name) => walk(root).filter((n) => n._cls && n._cls.has(name));
Object.defineProperty(Node.prototype, "parentElement", { get() { return this.parentNode; } });
Node.prototype.insertBefore = function (node, reference) {
  if (!reference) this.append(node);
  else reference.before(node);
  return node;
};
"""


def run_pure(script: str) -> dict:
    source = f"const C = require({json.dumps(str(CORE))});\n{script}"
    result = subprocess.run(["node", "-e", source], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def run_dom(script: str) -> dict:
    source = (FAKE_DOM + DOM_EXTRAS + script + "\nprocess.exit(0);\n").replace("__JS__", JS.as_uri()) \
        .replace("__HLJS__", str(HLJS))
    result = subprocess.run(["node", "--input-type=module", "-e", source], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
@pytest.mark.parametrize("path", TOUCHED_JS, ids=lambda p: p.name)
def test_javascript_syntax(path):
    result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_vscode_copy_of_the_core_is_identical():
    assert (VSCODE / "lib" / "code_render.js").read_bytes() == CORE.read_bytes()
    assert (VSCODE / "media" / "highlight.min.js").read_bytes() == HLJS.read_bytes()


def test_vscode_webview_loads_the_core_and_highlightjs_before_its_script():
    panel = (VSCODE / "lib" / "webview_scripts.js").read_text(encoding="utf-8")       # the order of src/chat_panel.js
    assert panel.index('"code_render.js"') < panel.index('"chat.js"')
    assert panel.index('"highlight.min.js"') < panel.index('"chat.js"')


# --------------------------------------------------------------------------- #
# Pure core
# --------------------------------------------------------------------------- #

@needs_node
def test_language_from_the_file_extension():
    out = run_pure("""
const paths = ["src/app.py", "a/b/C.TSX", "x.rs", "Makefile", "conf.toml", "page.html", "run.sh", "noext", "", "data.json", "q.unknownext"];
console.log(JSON.stringify(paths.map((p) => C.languageFromPath(p))));
""")
    assert out == ["python", "typescript", "rust", "makefile", "ini", "xml", "bash", "", "", "json", ""]


@needs_node
def test_line_diff_and_hunks_with_context_and_numbers():
    out = run_pure("""
const before = Array.from({ length: 12 }, (_, i) => `l${i + 1}`).join("\\n");
const after = before.replace("l3", "L3").replace("l12", "l12\\nl13");
const hunks = C.buildHunks(C.lineDiff(before, after));
console.log(JSON.stringify({ titles: hunks.map(C.hunkTitle), first: hunks[0].lines.map((l) => [l.type[0], l.text, l.oldNo ?? null, l.newNo ?? null]),
  stats: C.diffStats(hunks), same: C.buildHunks(C.lineDiff("a\\nb", "a\\nb")).length }));
""")
    assert out["titles"] == ["@@ -1,6 +1,6 @@", "@@ -10,3 +10,4 @@"]
    assert out["first"][:4] == [["c", "l1", 1, 1], ["c", "l2", 2, 2], ["r", "l3", 3, None], ["a", "L3", None, 3]]
    assert out["stats"] == {"added": 2, "removed": 1}
    assert out["same"] == 0


@needs_node
def test_line_diff_of_a_huge_change_falls_back_to_removed_then_added():
    """Above the DP bound the middle is shown as a block replacement (no quadratic blow-up)."""
    out = run_pure("""
const a = Array.from({ length: 1500 }, (_, i) => `a${i}`).join("\\n");
const b = Array.from({ length: 1500 }, (_, i) => `b${i}`).join("\\n");
const ops = C.lineDiff(a, b);
console.log(JSON.stringify({ n: ops.length, firstAdded: ops.findIndex((o) => o.type === "added"), lastRemoved: ops.map((o) => o.type).lastIndexOf("removed") }));
""")
    assert out == {"n": 3000, "firstAdded": 1500, "lastRemoved": 1499}


@needs_node
def test_unified_diff_of_an_edit_result_and_its_truncation():
    out = run_pure(r"""
const result = "File edited: calc.py (+1 lines)\n--- a/calc.py\n+++ b/calc.py\n@@ -10,3 +10,4 @@ def add\n     x = 1\n-    return x\n+    y = 2\n+    return x + y\n \n\n  10 | excerpt\n- not part of the diff\n";
const files = C.resultDiff("edit_file", result);
const cut = "--- a/c.py\n+++ b/c.py\n@@ -1,50 +1,50 @@\n a\n-b\n+c\n... (40 diff lines omitted)\n";
const bare = C.parseUnifiedDiff("@@ -3 +3 @@\n-x\n+y\n", "f.go");
const multi = C.parseUnifiedDiff("--- a/one.py\n+++ b/one.py\n@@ -1 +1 @@\n-a\n+b\n--- /dev/null\n+++ b/two.js\n@@ -0,0 +1,2 @@\n+x\n+y\n");
console.log(JSON.stringify({
  path: files[0].path, header: files[0].hunks[0].header,
  lines: files[0].hunks[0].lines.map((l) => [l.type[0], l.text, l.oldNo, l.newNo]),
  truncated: C.resultDiff("edit_file", cut), other: C.resultDiff("web_search", result),
  bare: [bare[0].path, bare[0].hunks[0].lines.map((l) => [l.oldNo, l.newNo])],
  multi: multi.map((f) => [f.path, f.oldPath, C.diffStats([f])]),
}));
""")
    assert out["path"] == "calc.py" and out["header"] == "def add"
    assert out["lines"] == [["c", "    x = 1", 10, 10], ["r", "    return x", 11, None], ["a", "    y = 2", None, 11],
                            ["a", "    return x + y", None, 12], ["c", "", 12, 13]]
    assert out["truncated"] is None            # a diff cut short by the engine: the one of the arguments stays
    assert out["other"] is None
    assert out["bare"] == ["f.go", [[3, None], [None, 3]]]
    assert out["multi"] == [["one.py", "one.py", {"added": 1, "removed": 1}], ["two.js", "/dev/null", {"added": 2, "removed": 0}]]


@needs_node
def test_tool_code_view_of_each_tool():
    out = run_pure(r"""
const views = {
  write: C.toolCodeView("write_file", { path: "app/main.py", content: "print(1)\n" }),
  edit: C.toolCodeView("edit_file", JSON.stringify({ path: "s.ts", old_text: "a\nb", new_text: "a\nB\nc", replace_all: true })),
  multi: C.toolCodeView("multi_edit", { path: "m.rs", edits: [{ old_text: "x", new_text: "y" }, { old_text: "p", new_text: "q" }, "junk"] }),
  symbol: C.toolCodeView("replace_symbol", { path: "k.py", symbol: "Calc.add", new_code: "def add(a, b):\n    return a + b" }),
  patch: C.toolCodeView("apply_patch", { patch: "--- a/z.go\n+++ b/z.go\n@@ -1 +1 @@\n-a\n+b\n" }),
  python: C.toolCodeView("python_session", { code: "import os" }),
  shell: C.toolCodeView("run_shell", { command: "ls -la", cwd: "/tmp" }),
  session: C.toolCodeView("shell_session", { action: "list" }),
  other: C.toolCodeView("web_search", { query: "x" }),
  noop: C.toolCodeView("edit_file", { path: "s.ts", old_text: "same", new_text: "same" }),
};
const brief = (v) => v && { kind: v.kind, path: v.path, language: v.language, numbered: v.numbered ?? null, rest: v.rest,
  stats: v.files ? C.diffStats(v.files) : null, hunks: v.files ? v.files[0].hunks.map((h) => h.header) : null };
console.log(JSON.stringify(Object.fromEntries(Object.entries(views).map(([k, v]) => [k, brief(v)]))));
""")
    assert out["write"] == {"kind": "file", "path": "app/main.py", "language": "python", "numbered": None, "rest": {},
                            "stats": None, "hunks": None}
    assert out["edit"]["kind"] == "diff" and out["edit"]["language"] == "typescript" and out["edit"]["numbered"] is False
    assert out["edit"]["stats"] == {"added": 2, "removed": 1} and out["edit"]["rest"] == {"replace_all": True}
    assert out["multi"]["stats"] == {"added": 2, "removed": 2} and out["multi"]["hunks"] == ["", ""]
    assert out["symbol"]["stats"] == {"added": 2, "removed": 0} and out["symbol"]["hunks"] == ["Calc.add"]
    assert out["patch"]["path"] == "z.go" and out["patch"]["numbered"] is True and out["patch"]["language"] == "go"
    assert out["python"]["kind"] == "command" and out["python"]["language"] == "python"
    assert out["shell"]["language"] == "bash" and out["shell"]["rest"] == {"cwd": "/tmp"}
    assert out["session"] is None and out["other"] is None and out["noop"] is None


@needs_node
def test_highlighted_lines_are_balanced_and_carry_no_foreign_markup():
    out = run_pure(r"""
const split = C.splitHighlightedLines('<span class="hljs-string">&quot;&quot;&quot;a\nb&quot;&quot;&quot;</span> x &lt; 1\n<img src=x onerror=alert(1)><span class="x" onclick="y">z</span>');
const balanced = split.every((line) => (line.match(/<span /g) || []).length === (line.match(/<\/span>/g) || []).length);
console.log(JSON.stringify({ split, balanced }));
""")
    split = out["split"]
    assert out["balanced"] and len(split) == 3
    assert split[0] == '<span class="hljs-string">&quot;&quot;&quot;a</span>'
    assert split[1].startswith('<span class="hljs-string">b&quot;&quot;&quot;</span> x &lt; 1')
    assert "<img" not in split[2] and "&lt;img" in split[2]
    assert '<span class="x"' not in split[2] and "</span>" not in split[2]   # a span with other attributes is text


@needs_node
def test_highlighted_lines_of_a_real_hljs_output_keep_multiline_strings():
    out = run_pure(f"""
const hljs = new Function(require("fs").readFileSync({json.dumps(str(HLJS))}, "utf8") + ";return hljs;")();
const lines = ['def f():', '    s = \"\"\"one', 'two\"\"\"', '    return s'];
console.log(JSON.stringify({{ html: C.highlightLines(hljs, lines, "python"), unknown: C.highlightLines(hljs, lines, "nolang"),
  none: C.highlightLines(null, lines, "python") }}));
""")
    assert out["html"][2].startswith('<span class="hljs-string">two')     # the string goes on across the line end
    assert '<span class="hljs-keyword">def</span>' in out["html"][0]
    assert out["unknown"] is None and out["none"] is None


@needs_node
def test_ansi_codes_become_segments_or_are_stripped():
    out = run_pure(r"""
const text = "\u001b[1;31mFAILED\u001b[0m tests/x.py\n\u001b[32mok\u001b[39m \u001b[38;5;12mbright\u001b[m \u001b[48;5;200mx\u001b[0m\n10%\r50%\r100%\n\u001b]0;title\u0007\u001b[2Kdone";
console.log(JSON.stringify({ segments: C.ansiSegments(text), plain: C.stripAnsi(text), has: [C.hasAnsi(text), C.hasAnsi("plain")] }));
""")
    assert out["plain"] == "FAILED tests/x.py\nok bright x\n100%\ndone"
    assert out["has"] == [True, False]
    segments = {segment["text"]: segment["classes"] for segment in out["segments"]}
    assert segments["FAILED"] == ["ansi-bold", "ansi-fg-red"]
    assert segments["ok"] == ["ansi-fg-green"]
    assert segments["bright"] == ["ansi-fg-bright-blue"]
    assert segments[" x\n100%\ndone"] == []       # 256-colour background beyond the 16 named ones: dropped
    assert all("\u001b" not in segment["text"] for segment in out["segments"])


@needs_node
def test_limit_lines():
    out = run_pure("""console.log(JSON.stringify([C.limitLines("a\\nb\\nc\\n", 2), C.limitLines(["x"], 5), C.limitLines("", 3)]));""")
    assert out == [{"lines": ["a", "b"], "hidden": 1}, {"lines": ["x"], "hidden": 0}, {"lines": [], "hidden": 0}]


# --------------------------------------------------------------------------- #
# Web tool steps
# --------------------------------------------------------------------------- #

TURN = """
const { AssistantTurnView } = await import("__JS__/components/turn_views.js");
const view = new AssistantTurnView({ client: {}, onOpenCanvas() {}, avatarUrl: "" });
document.body.append(view.root);
// the detail of a step is built when it is opened (tool_step.js): build it to look inside, open or not
const step = (id) => { const s = view.toolSteps.get(id); s.build(); return s.details; };
"""


@needs_node
def test_edit_step_shows_a_coloured_diff_with_counts_open_when_small():
    out = run_dom(TURN + r"""
loadHljs();
view.addToolCall({ call_id: "e1", name: "edit_file", arguments: { path: "src/calc.py", old_text: "def add(a, b):\n    return a", new_text: "def add(a, b):\n    return a + b\n# done" } });
const details = step("e1");
const summary = details.children[0];
const before = { open: details.open, file: byClass(summary, "tool-file")[0].textContent,
  added: byClass(summary, "diff-stat-added")[0]?.textContent, removed: byClass(summary, "diff-stat-removed")[0]?.textContent,
  rows: byClass(details, "cv-row").map((r) => [...r._cls].filter((c) => c !== "cv-row").join(" ")),
  numbers: byClass(details, "cv-num").length, coloured: html(details).includes("hljs-keyword"),
  label: walk(details).some((n) => n._cls?.has("tool-detail-label") && n.textContent === "Arguments") };
view.setToolResult({ call_id: "e1", ok: true, output: "File edited: src/calc.py (+1 lines)\n--- a/src/calc.py\n+++ b/src/calc.py\n@@ -4,2 +4,3 @@\n def add(a, b):\n-    return a\n+    return a + b\n+# done\n" });
const after = { numbers: byClass(details, "cv-num").map((n) => n.textContent), hunks: byClass(details, "cv-hunk").map((n) => n.textContent),
  added: byClass(summary, "diff-stat-added")[0]?.textContent };
console.log(JSON.stringify({ before, after }));
""")
    before, after = out["before"], out["after"]
    assert before["open"] is True and before["file"] == "calc.py"
    assert before["added"] == "+2" and before["removed"] == "−1"
    assert before["rows"] == ["cv-context", "cv-removed", "cv-added", "cv-added"]
    assert before["numbers"] == 0                   # positions are unknown from the arguments
    assert before["coloured"] and not before["label"]
    assert after["hunks"] == ["@@ -4,2 +4,3 @@"]
    assert after["numbers"] == ["4", "4", "5", "", "", "5", "", "6"]
    assert after["added"] == "+2"


@needs_node
def test_large_edit_is_folded_and_long_files_are_bounded():
    out = run_dom(TURN + r"""
const big = Array.from({ length: 5000 }, (_, i) => `line ${i}`).join("\n");
view.addToolCall({ call_id: "w", name: "write_file", arguments: { path: "big.txt", content: big } });
view.addToolCall({ call_id: "e", name: "edit_file", arguments: { path: "a.js", old_text: Array.from({ length: 30 }, (_, i) => `a${i}`).join("\n"), new_text: Array.from({ length: 30 }, (_, i) => `b${i}`).join("\n") } });
const write = step("w");
const first = byClass(write, "cv-row").length;
const more = byClass(write, "code-view-more")[0];
const label = more.textContent;
more.click();
const second = byClass(write, "cv-row").length;
const note = byClass(write, "code-view-note")[0];
console.log(JSON.stringify({ writeOpen: Boolean(write.open), editOpen: Boolean(step("e").open), first, label, second, moreHidden: more.hidden,
  note: note.hidden ? null : note.textContent, stat: byClass(write.children[0], "diff-stat-added")[0].textContent }));
""")
    assert out["writeOpen"] is False and out["editOpen"] is False
    assert out["first"] == 40 and out["label"] == "Show all 5000 lines"
    assert out["second"] == 3000 and out["moreHidden"] is True
    assert out["note"] == "2000 more lines not shown"
    assert out["stat"] == "+5000"


@needs_node
def test_untrusted_arguments_are_never_inserted_as_markup():
    out = run_dom(TURN + r"""
const evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
view.addToolCall({ call_id: "plain", name: "write_file", arguments: { path: "evil.html", content: evil } });
const withoutHljs = { html: html(step("plain")), text: byClass(step("plain"), "cv-text").map((n) => n.textContent) };
loadHljs();
view.addToolCall({ call_id: "hl", name: "write_file", arguments: { path: "evil.html", content: evil } });
view.addToolCall({ call_id: "path", name: "edit_file", arguments: { path: '<img src=x onerror="y">.py', old_text: "a", new_text: evil } });
console.log(JSON.stringify({ withoutHljs, hl: html(step("hl")), path: html(step("path")),
  pathText: byClass(step("path"), "tool-file")[0].textContent }));
""")
    assert out["withoutHljs"]["html"].strip() == ""
    assert out["withoutHljs"]["text"] == ['<img src=x onerror="alert(1)"><script>alert(2)</script>']
    for markup in (out["hl"], out["path"]):
        assert "<img" not in markup and "<script" not in markup and "&lt;" in markup
    assert out["pathText"] == '<img src=x onerror="y">.py'


@needs_node
def test_command_steps_are_highlighted_and_outputs_keep_ansi_colours():
    out = run_dom(TURN + r"""
loadHljs();
view.addToolCall({ call_id: "py", name: "run_python", arguments: { code: "import os\nprint(os.getcwd())", filename: "probe.py" } });
view.addToolCall({ call_id: "sh", name: "run_shell", arguments: { command: "pytest -q" } });
view.setToolResult({ call_id: "sh", ok: false, output: "\u001b[31mFAILED\u001b[0m test_x\n\u001b[32m1 passed\u001b[0m" });
view.addToolCall({ call_id: "ws", name: "web_search", arguments: { query: "carlegid" } });
const output = (step("sh"), view.toolSteps.get("sh").output);
console.log(JSON.stringify({
  python: html(step("py")).includes("hljs-keyword"), pyNumbers: byClass(step("py"), "cv-num").length,
  rest: byClass(step("py"), "tool-arguments-rest")[0]?.textContent, shNumbers: byClass(step("sh"), "cv-num").length,
  language: byClass(step("sh"), "code-view-language")[0].textContent,
  output: output.textContent, red: byClass(output, "ansi-fg-red").map((n) => n.textContent),
  search: walk(step("ws")).some((n) => n._cls?.has("tool-detail-label") && n.textContent === "Arguments"),
  searchCode: byClass(step("ws"), "code-view").length,
}));
""")
    assert out["python"] and out["pyNumbers"] == 2 and out["rest"] == "filename: probe.py"
    assert out["shNumbers"] == 0 and out["language"] == "bash"
    assert out["output"] == "FAILED test_x\n1 passed" and out["red"] == ["FAILED"]
    assert out["search"] and out["searchCode"] == 0


@needs_node
def test_history_arguments_stored_as_json_text_render_the_same():
    out = run_dom(TURN + r"""
view.addToolCall({ call_id: "s", name: "multi_edit", arguments: JSON.stringify({ path: "x.c", edits: [{ old_text: "a", new_text: "b" }] }) });
console.log(JSON.stringify({ rows: byClass(step("s"), "cv-row").length, stat: byClass(step("s"), "diff-stat")[0].textContent }));
""")
    assert out == {"rows": 2, "stat": "+1−1"}


# --------------------------------------------------------------------------- #
# Answers: the code block being streamed
# --------------------------------------------------------------------------- #

STREAM = """
globalThis.marked = { setOptions() {}, parse: (text) => {
  const match = text.match(/```(\\w+)\\n([\\s\\S]*?)(```|$)/);
  if (!match) return `<p>${text}</p>`;
  const code = new Node("code"); code.className = `language-${match[1]}`; code._text = match[2];
  const pre = new Node("pre"); pre.append(code); return pre;
} };
Object.defineProperty(Node.prototype, "innerHTML", {
  set(value) { this.replaceChildren(); if (value instanceof Node) { this.append(value); return; } this._html = String(value); },
  get() { return this._html || ""; },
});
// the r11 fake matches "pre > code" as a tag name: answer the code elements under a <pre>
const plainQuery = Node.prototype.querySelectorAll;
Node.prototype.querySelectorAll = function (selector) {
  if (selector === "pre > code") return walk(this).filter((n) => n.tagName === "CODE" && n.parentNode?.tagName === "PRE");
  return plainQuery.call(this, selector);
};
Node.prototype.querySelector = function (selector) { return this.querySelectorAll(selector)[0] || null; };
"""


@needs_node
def test_streaming_code_tail_is_coloured_until_it_gets_expensive():
    out = run_dom(STREAM + TURN + r"""
loadHljs();
const segment = view.startSegment();
segment.text = "```python\ndef f():\n    return 1\n";
view.renderStreaming(segment);
const coloured = html(segment.textHost).includes("hljs-keyword");
// a machine where colouring the tail is slow: the rest of the segment streams uncoloured
const realNow = performance.now.bind(performance);
let clock = 0;
performance.now = () => (clock += 1000);
segment.text += "x = 2\n";
view.renderStreaming(segment);
const slowFlag = segment.colourTail;
segment.text += "y = 3\n";
view.renderStreaming(segment);
performance.now = realNow;
const lastCode = walk(segment.textHost).filter((n) => n.tagName === "CODE").pop();
console.log(JSON.stringify({ coloured, slowFlag, laterPlain: !lastCode._html, final: (() => { view.renderText(segment, false); return html(segment.textHost).includes("hljs-keyword"); })() }));
""")
    assert out["coloured"] is True
    assert out["slowFlag"] is False and out["laterPlain"] is True
    assert out["final"] is True


def test_web_code_view_css_defines_diff_and_ansi_styles():
    css = (INTERFACE / "css" / "chat.css").read_text(encoding="utf-8")
    for selector in (".cv-added", ".cv-removed", ".cv-hunk", ".diff-stat-added", ".diff-stat-removed", ".ansi-fg-red",
                     ".code-view-more"):
        assert selector in css
    vscode_css = (VSCODE / "media" / "chat.css").read_text(encoding="utf-8")
    for selector in ("pre.code-diff", ".hljs-keyword", "body.vscode-light", ".ansi-fg-red", "--vscode-terminal-ansiRed"):
        assert selector in vscode_css

