"""
The shared terminal panel of the web interface (interface/js/components/terminal_panel.js, utils/ansi_text.js, T44),
run in node with a minimal fake DOM:
  - ANSI colours become text spans with classes (never HTML), other escapes and control characters are dropped, an
    escape cut between two chunks is completed by the next one;
  - the stream's state draws one tab per terminal (Shell, every process with its state) and Stop for a running one;
    output goes to its terminal as spans, bounded, with "bytes not shown" when the engine skipped some;
  - a command typed in the box goes to the engine's terminal route; its permission dialog is shown and closed; a
    refusal is shown and the command stays in the box; Stop calls the engine with the process name.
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
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.listeners = {};
    this.className = ""; this._text = ""; this.parentNode = null; this.hidden = false; this.disabled = false;
    this.style = {}; this.value = ""; this.scrollTop = 0; this.scrollHeight = 0; this.clientHeight = 0; }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((n) => n !== this); }
  removeChild(node) { this.children = this.children.filter((n) => n !== node); }
  get firstChild() { return this.children[0] || null; }
  setAttribute(name, value) { this.attrs[name] = String(value); if (name === "class") this.className = String(value); }
  getAttribute(name) { return this.attrs[name]; }
  addEventListener(name, handler) { (this.listeners[name] ||= []).push(handler); }
  dispatch(name, event = {}) { return Promise.all((this.listeners[name] || []).map((h) => h({ preventDefault() {}, ...event }))); }
  click() { return this.dispatch("click"); }
  focus() {}
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((n) => n.textContent).join(""); }
  set innerHTML(value) { this._html = String(value); this.firstElementChild = new FakeNode("svg"); }
  get classList() { const self = this; return { add(c) { self.className += ` ${c}`; }, remove() {}, toggle() {},
    contains: (c) => self.className.split(" ").includes(c) }; }
}
globalThis.Node = FakeNode;
globalThis.window = { innerWidth: 1200 };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.document = { createElement: (tag) => new FakeNode(tag), createTextNode: (text) => { const n = new FakeNode("#text");
  n._text = String(text); return n; }, getElementById: () => null, documentElement: {}, querySelectorAll: () => [],
  addEventListener() {} };
function walk(node, out = []) { out.push(node); node.children.forEach((child) => walk(child, out)); return out; }
const byClass = (root, name) => walk(root).filter((n) => n.className.split(" ").includes(name));
const byTag = (root, tag) => walk(root).filter((n) => n.tagName === tag.toUpperCase());
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
"""


def run_node(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", (FAKE_DOM + script).replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_ansi_colours_are_text_runs_and_other_escapes_are_dropped():
    out = run_node(r"""
const { AnsiParser, localUrls, isLocalUrl } = await import("__JS__/utils/ansi_text.js");
const parser = new AnsiParser();
const first = parser.feed("plain \x1b[1;31mred bold\x1b[0m \x1b]0;title\x07\x1b[2Kgone\x1b[3");
const second = parser.feed("2mgreen\x1b[0m\r\nend\x07<b>x</b>");
const bright = new AnsiParser().feed("\x1b[94mblue\x1b[39;44mbg");
console.log(JSON.stringify({ first, second, bright,
  urls: localUrls("\x1b[36mhttp://localhost:5173/\x1b[0m http://0.0.0.0:8000. https://example.com http://192.168.1.2:80"),
  local: ["http://localhost:3000/a", "https://127.0.0.1:8443", "http://[::1]:5000", "http://example.com",
          "http://localhost.evil.com", "javascript:alert(1)", "http://user:pw@localhost:1/"].map(isLocalUrl) }));
""")
    assert out["first"] == [{"text": "plain ", "classes": ""}, {"text": "red bold", "classes": "ansi-fg-1 ansi-bold"},
                            {"text": " gone", "classes": ""}]
    assert out["second"] == [{"text": "green", "classes": "ansi-fg-2"}, {"text": "\nend<b>x</b>", "classes": ""}]
    assert out["bright"] == [{"text": "blue", "classes": "ansi-fg-4 ansi-bright"}, {"text": "bg", "classes": "ansi-bg-4"}]
    assert out["urls"] == ["http://localhost:5173/", "http://localhost:8000"]
    assert out["local"] == [True, True, True, False, False, False, False]


PANEL = r"""
const { TerminalPanel } = await import("__JS__/components/terminal_panel.js");
const calls = { runs: [], stops: [], shown: [], dismissed: [], previews: [] };
let reply = [];
const client = {
  terminalStream: () => new Promise(() => {}),
  terminalRun: async (id, command, onEvent) => { calls.runs.push([id, command]); for (const e of reply) onEvent(e); },
  terminalStop: async (id, name) => { calls.stops.push([id, name]); return { stopped: true }; },
};
const permissions = { show: (e) => calls.shown.push(e.request_id), dismiss: (id) => calls.dismissed.push(id) };
const panel = new TerminalPanel({ client, conversationId: "c1", permissions, onPreview: (url) => calls.previews.push(url) });
"""


@needs_node
def test_the_panel_draws_the_terminals_and_their_output_as_text():
    out = run_node(PANEL + r"""
panel.handle({ type: "terminal_state", shell: { open: true, cwd: "/p", source: "shell" }, processes: [
  { name: "dev", source: "bg:dev", command: "npm run dev", running: true, exit_code: null,
    urls: ["http://localhost:5173/"], task_id: "t1" },
  { name: "lint", source: "bg:lint", command: "ruff", running: false, exit_code: 1, urls: [], task_id: "t2" }] });
panel.handle({ type: "terminal_output", source: "shell", data: "\x1b[2m[agent]\x1b[0m $ ls\n<img src=x onerror=1>\n", missed: 0 });
panel.handle({ type: "terminal_output", source: "bg:dev", data: "ready \x1b[32mok\x1b[0m\n", missed: 5000 });
const tabs = byClass(panel.root, "terminal-tab").map((n) => [n.textContent, n.className]);
const shellText = panel.views.get("shell").output.textContent;
const html = walk(panel.root).some((n) => n._html !== undefined && n.tagName !== "SPAN");
await byClass(panel.root, "terminal-tab")[1].click();
const devText = panel.views.get("bg:dev").output.textContent;
const coloured = byTag(panel.views.get("bg:dev").output, "span").map((n) => n.className);
const buttons = byTag(panel.actions, "button").map((n) => n.textContent);
await byTag(panel.actions, "button").find((n) => n.textContent === "Stop").click();
await byClass(panel.actions, "terminal-preview")[0].click();
for (let i = 0; i < 4100; i += 1) panel.handle({ type: "terminal_output", source: "shell", data: `l${i}\n`, missed: 0 });
console.log(JSON.stringify({ tabs, shellText, html, devText, coloured, buttons, calls,
  kept: panel.views.get("shell").output.children.length, last: panel.views.get("shell").output.textContent.slice(-6) }));
""")
    assert [t[0] for t in out["tabs"]] == ["Shell", "dev", "lint"]
    assert "running" in out["tabs"][0][1] and "running" in out["tabs"][1][1] and "failed" in out["tabs"][2][1]
    assert out["shellText"] == "[agent] $ ls\n<img src=x onerror=1>\n" and out["html"] is False
    assert out["devText"].startswith("… 5000 bytes not shown …") and out["devText"].endswith("ready ok\n")
    assert "ansi-fg-2" in out["coloured"]
    assert out["buttons"] == ["Stop", "Preview http://localhost:5173/"]
    assert out["calls"]["stops"] == [["c1", "dev"]] and out["calls"]["previews"] == ["http://localhost:5173/"]
    assert out["kept"] <= 4000 and out["last"] == "l4099\n"


@needs_node
def test_a_typed_command_goes_to_the_engine_with_its_dialogs_and_a_refusal_is_shown():
    out = run_node(PANEL + r"""
panel.input.value = "npm test";
reply = [{ type: "permission_request", request_id: "p1", tool: "shell_session", summary: "Run", warning: "" },
         { type: "permission_resolved", request_id: "p1", decision: "deny" },
         { type: "terminal_result", ok: false, ran: false, exit_code: null, output: "the user DENIED it" }];
await panel.submit();
const refused = { box: panel.input.value, message: panel.message.textContent };
reply = [{ type: "terminal_result", ok: true, ran: true, exit_code: 0, output: "ok" }];
panel.input.value = "echo ok";
await panel.input.dispatch("keydown", { key: "Enter" });
await tick();
console.log(JSON.stringify({ refused, calls, box: panel.input.value, running: panel.running }));
""")
    assert out["calls"]["runs"] == [["c1", "npm test"], ["c1", "echo ok"]]
    assert out["calls"]["shown"] == ["p1"] and "p1" in out["calls"]["dismissed"]
    assert out["refused"] == {"box": "npm test", "message": "Not run: the user DENIED it"}
    assert out["box"] == "" and out["running"] is False
