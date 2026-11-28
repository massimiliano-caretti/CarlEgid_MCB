"""
The voice studio's sample chooser (engine/assistant/artifacts/kinds/assets/voice_samples.js) in node with a small fake
DOM: "Upload a file" opens the owner's recordings and samples (carlegid.speech.samples) in the server's order, each
with its date and length; play fetches the WAV once and plays it, choosing it makes it the sample with no second
fetch and closes the chooser; "Other file from the computer…" opens the page's own file input; Escape closes;
outside CarlEgid the button opens the file input directly. The page wires it and keeps the input unchanged.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

SCRIPT = r"""
const fs = require("fs");
class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.className = "";
    this.textContent = ""; this.hidden = false; this.dataset = {}; this.classes = new Set(); this.focused = false; }
  append(...nodes) { nodes.forEach((n) => this.children.push(n)); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  fire(name, extra = {}) { (this.listeners[name] || []).forEach((fn) => fn({ currentTarget: this, preventDefault() {},
    stopPropagation() {}, ...extra })); }
  click() { this.clicked = (this.clicked || 0) + 1; this.fire("click"); }
  focus() { this.focused = true; }
  get classList() { const s = this.classes; return { add: (c) => s.add(c), remove: (c) => s.delete(c), contains: (c) => s.has(c) }; }
  all() { return [this].concat(...this.children.map((c) => c.all())); }
  querySelector(sel) { const cls = sel.slice(1); return this.all().find((n) => n !== this && n.className.split(" ").includes(cls)) || null; }
}
const played = [];
global.window = global;
global.document = { createElement: (tag) => new El(tag) };
global.Audio = class { constructor() { this.src = ""; this.listeners = {}; } play() { played.push(this.src); return Promise.resolve(); }
  pause() {} addEventListener(n, fn) { this.listeners[n] = fn; } };
global.URL.createObjectURL = (blob) => "blob:" + blob.name;
global.URL.revokeObjectURL = () => {};
eval(fs.readFileSync(process.argv[2], "utf8"));
const tick = () => new Promise((r) => setTimeout(r, 0));
function iconButton(cls, icon, label, onClick) {
  const b = new El("button"); b.className = cls; b.attrs["aria-label"] = label; b.icon = icon;
  b.addEventListener("click", (event) => onClick(event)); return b;
}
const rows = [
  { id: "recording:20261116-101500-000001", kind: "recording", name: "20261116-101500-000001",
    created: "2026-11-16T09:15:00+00:00", seconds: 8.4, size: 400000 },
  { id: "voice:main_profile", kind: "voice", name: "MainProfile", created: "2026-10-01T08:00:00+00:00", seconds: 30, size: 1440044 },
];
const asked = [], chosen = [];
const g = { speech: { samples: async () => ({ samples: rows, total: 2 }),
                      sample: async (id) => { asked.push(id); return { name: id + ".wav", type: "audio/wav" }; } } };
(async () => {
  const button = new El("button"), input = new El("input"), panel = new El("div");
  panel.hidden = true;
  const statuses = [];
  const chooser = CarlEgidVoiceSamples({ g, t: (s, v) => s.replace("{name}", v ? v.name : ""), button, input, panel,
    iconButton, setSample: (file) => chosen.push(file.name), status: (m) => statuses.push(m) });
  button.click(); await tick(); await tick();
  const list = panel.children[1];
  const shown = list.children.map((li) => ({ id: li.children[1].dataset.sample, label: li.children[1].children[0].textContent,
    meta: li.children[1].children[1].textContent, play: li.children[0].icon }));
  const open = { hidden: panel.hidden, expanded: button.attrs["aria-expanded"], role: panel.attrs.role,
    focused: list.children[0].children[1].focused, empty: panel.children[2].hidden };
  list.children[0].children[0].click(); await tick(); await tick();
  const playing = { asked: asked.slice(), played: played.slice(), on: list.children[0].children[0].classes.has("on") };
  list.children[0].children[1].click(); await tick(); await tick();
  const picked = { asked: asked.slice(), chosen: chosen.slice(), hidden: panel.hidden, focus: button.focused };
  button.click(); await tick(); await tick();
  panel.children[3].click();
  const other = { input: input.clicked || 0, hidden: panel.hidden };
  button.click(); await tick();
  panel.fire("keydown", { key: "Escape" });
  const escaped = panel.hidden;
  const bare = new El("button"), bareInput = new El("input"), barePanel = new El("div");
  barePanel.hidden = true;
  CarlEgidVoiceSamples({ g: null, t: (s) => s, button: bare, input: bareInput, panel: barePanel, iconButton,
    setSample() {}, status() {} });
  bare.click();
  console.log(JSON.stringify({ shown, open, playing, picked, other, escaped,
    outside: { input: bareInput.clicked || 0, panel: barePanel.hidden }, statuses }));
})();
"""


@needs_node
def test_the_chooser_lists_plays_chooses_and_falls_back_to_the_computer(tmp_path):
    runner = tmp_path / "chooser.js"
    runner.write_text(SCRIPT, encoding="utf-8")
    done = subprocess.run(["node", str(runner), str(ASSETS / "voice_samples.js")], capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert [row["id"] for row in out["shown"]] == ["recording:20261116-101500-000001", "voice:main_profile"]
    assert [row["label"] for row in out["shown"]] == ["Recording", "Sample of MainProfile"]
    assert out["shown"][0]["meta"].endswith(" · 0:08") and out["shown"][1]["meta"].endswith(" · 0:30")
    assert {row["play"] for row in out["shown"]} == {"play"}
    assert out["open"] == {"hidden": False, "expanded": "true", "role": "dialog", "focused": True, "empty": True}
    assert out["playing"] == {"asked": ["recording:20261116-101500-000001"],
                              "played": ["blob:recording:20261116-101500-000001.wav"], "on": True}
    assert out["picked"] == {"asked": ["recording:20261116-101500-000001"],          # fetched once
                             "chosen": ["recording:20261116-101500-000001.wav"], "hidden": True, "focus": True}
    assert out["other"] == {"input": 1, "hidden": True}
    assert out["escaped"] is True
    assert out["outside"] == {"input": 1, "panel": True} and out["statuses"] == []


def test_the_page_wires_the_chooser_and_keeps_the_file_input():
    page = kinds.render_parts("voice", {"script.txt": "Ciao."}, "Studio")[0]["index.html"].decode("utf-8")
    assert 'data-act="upload"' in page and '<div class="vs-samples" hidden></div>' in page
    assert '<input type="file" accept="audio/*" data-input="sample" hidden>' in page
    assert page.index("root.CarlEgidVoiceSamples = function") < page.index("var chooser = root.CarlEgidVoiceSamples")
    assert "Other file from the computer…" in page and 'data-act="record"' in page
