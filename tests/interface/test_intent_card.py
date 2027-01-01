"""
"Here is what I understood" card (interface/js/components/intent_card.js, Intent Contract P15) and the informational
scope notes of the requirements panel (P16), rendered in node with a minimal fake DOM:
  - goal, constraints, assumptions shown; unknowns highlighted and the card open only when there are some;
  - model text is never HTML (only the icon uses innerHTML);
  - "Correct" only prefills the composer (onCorrect), never sends; without onCorrect (shared / read-only) no button;
  - one card per turn through AssistantTurnView.addAttachment, also when the history is redrawn (reload).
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
    this._text = ""; this.parentNode = null; this.hidden = false; }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  prepend(...nodes) { for (const node of nodes.reverse()) { node.parentNode = this; this.children.unshift(node); } }
  insertBefore(node, ref) { const i = this.children.indexOf(ref); node.parentNode = this;
    if (i < 0) this.children.push(node); else this.children.splice(i, 0, node); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((n) => n !== this); }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(name, handler) { (this.listeners[name] ||= []).push(handler); }
  click() { (this.listeners.click || []).forEach((handler) => handler({ preventDefault() {} })); }
  get classList() { const self = this; return { add(c) { self.className += ` ${c}`; }, remove() {}, toggle() {},
    contains: (c) => self.className.split(" ").includes(c) }; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((n) => n.textContent).join(""); }
  set innerHTML(value) { this._html = String(value); this.firstElementChild = new FakeNode("svg"); }
}
globalThis.Node = FakeNode;
// Vendor libraries the turn views load at import time (never used by these cards)
globalThis.window = { marked: { setOptions() {} }, DOMPurify: () => ({ addHook() {}, sanitize: (html) => html }) };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = { createElement: (tag) => new FakeNode(tag), createTextNode: (text) => { const n = new FakeNode("#text");
  n._text = String(text); return n; }, getElementById: () => null, documentElement: {} };
function walk(node, out = []) { out.push(node); node.children.forEach((child) => walk(child, out)); return out; }
const byClass = (root, name) => walk(root).filter((n) => n.className.split(" ").includes(name));
"""


def run_node(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", (FAKE_DOM + script).replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_intent_card_shows_the_contract_escaped_and_correct_only_prefills():
    out = run_node("""
const { renderIntentCard } = await import("__JS__/components/intent_card.js");
const evil = '<img src=x onerror="alert(1)">';
const card = { id: "intent-1", kind: "intent", goal: `Fix the parser ${evil}`, action: "modify",
  constraints: ["don't touch config.py", { text: "keep the API", key: "keep the API", params: {} }, null, 42, { bad: 1 }],
  assumptions: ["dates are ISO 8601"], unknowns: ["which timezone?"], format: "max_sentences:2" };
const prefilled = [];
const root = renderIntentCard(card, { onCorrect: (text) => prefilled.push(text) });
const html = walk(root).filter((n) => n._html !== undefined).map((n) => n._html);
const buttons = walk(root).filter((n) => n.tagName === "button");
buttons[0].click();
const readOnly = renderIntentCard(card, {});
const quiet = renderIntentCard({ kind: "intent", goal: "Add a CLI flag", constraints: [], assumptions: [], unknowns: [] }, {});
console.log(JSON.stringify({
  tag: root.tagName, cls: root.className, open: root.attrs.open, text: root.textContent,
  unknowns: byClass(root, "intent-unknowns").map((n) => n.textContent),
  html, buttons: buttons.length, prefilled,
  readOnlyButtons: walk(readOnly).filter((n) => n.tagName === "button").length,
  quietOpen: quiet.attrs.open ?? null, quietCls: quiet.className,
  empty: renderIntentCard({ kind: "intent" }, {}), garbage: renderIntentCard({ kind: "intent", goal: { x: 1 }, unknowns: "x" }, {}),
}));
""")
    assert out["tag"] == "details" and "intent-card" in out["cls"] and "has-unknowns" in out["cls"]
    assert out["open"] == ""                                       # open: there are unknowns
    text = out["text"]
    for part in ("Here is what I understood", "Fix the parser <img src=x onerror=\"alert(1)\">", "don't touch config.py",
                 "keep the API", "42", "dates are ISO 8601", "which timezone?", "Action: modify",
                 "Answer format: at most 2 sentences", "Open points: 1"):
        assert part in text, part
    assert out["unknowns"] and "which timezone?" in out["unknowns"][0]
    assert out["html"] == []                                        # model text never goes through innerHTML
    assert out["buttons"] == 1 and out["prefilled"] == ["Correction: "]
    assert out["readOnlyButtons"] == 0                              # shared / read-only view: no Correct
    assert out["quietOpen"] is None and "has-unknowns" not in out["quietCls"]   # collapsed without unknowns
    assert out["empty"] is None and out["garbage"] is None


@needs_node
def test_assistant_turn_keeps_one_intent_card_and_redraws_it_from_history():
    out = run_node("""
const { AssistantTurnView } = await import("__JS__/components/turn_views.js");
const context = { client: { fileUrl: () => "" }, avatarUrl: "", onCorrect: () => {} };
const turn = new AssistantTurnView(context);
turn.addAttachment({ id: "i1", kind: "intent", goal: "first", unknowns: [] });
turn.addAttachment({ id: "i2", kind: "intent", goal: "second", unknowns: ["u"] });
const cards = byClass(turn.attachments, "intent-card");
// History redraw (reload): a new view, the saved attachment (file-less: no path, no name)
const reloaded = new AssistantTurnView({ client: { fileUrl: () => { throw new Error("no file"); } }, avatarUrl: "" });
reloaded.addAttachment({ id: "i2", kind: "intent", goal: "second", constraints: ["c"], unknowns: [] });
// Requirements panel: the informational notes (P16) under the checklist
turn.addAttachment({ id: "r1", kind: "requirements", items: [{ id: 1, text: "fix it", status: "met" }],
  notes: [{ text: "Also changed, apparently unrelated to the goal (for information, not an error): a.py",
            key: "Also changed, apparently unrelated to the goal (for information, not an error): {files}", params: { files: "a.py" } }] });
turn.addAttachment({ id: "r2", kind: "requirements", items: [{ id: 1, text: "fix it", status: "met" }] });
const notesAfter = byClass(turn.attachments, "todo-notes")[0];
console.log(JSON.stringify({ count: cards.length, text: cards[0].textContent,
  reloaded: byClass(reloaded.attachments, "intent-card").map((n) => n.textContent),
  reloadedButtons: walk(reloaded.attachments).filter((n) => n.tagName === "button").length,
  notesHidden: notesAfter.hidden }));
""")
    assert out["count"] == 1 and "second" in out["text"] and "first" not in out["text"]
    assert len(out["reloaded"]) == 1 and "second" in out["reloaded"][0] and "c" in out["reloaded"][0]
    assert out["reloadedButtons"] == 0                              # no onCorrect in that view: read-only
    assert out["notesHidden"] is True                               # the last requirements card has no notes


@needs_node
def test_requirements_panel_shows_the_scope_note():
    out = run_node("""
const { TodoPanel } = await import("__JS__/components/todo_panel.js");
const panel = new TodoPanel({ requirements: true });
panel.update({ items: [{ id: 1, text: "fix it", status: "met" }], notes: [{ text: "Also changed: <b>x</b>" }, "plain"] });
const notes = byClass(panel.root, "todo-note").map((n) => n.textContent);
const html = walk(panel.root).filter((n) => n._html !== undefined).length;
console.log(JSON.stringify({ notes, html, hidden: byClass(panel.root, "todo-notes")[0].hidden }));
""")
    assert out == {"notes": ["Also changed: <b>x</b>", "plain"], "html": 0, "hidden": False}


@needs_node
def test_chat_view_wires_correct_only_with_a_composer():
    out = run_node("""
const { ChatView } = await import("__JS__/components/chat_view.js");
const filled = [];
const main = new ChatView({ client: {}, onChoice: () => {} }, { onSuggestion: (text) => filled.push(text) });
main.turnContext.onCorrect("Correction: ");
const shared = new ChatView({ client: {} }, { onSuggestion: () => {}, onEditMessage: null });
console.log(JSON.stringify({ filled, shared: typeof shared.turnContext.onCorrect }));
""")
    assert out == {"filled": ["Correction: "], "shared": "undefined"}


@needs_node
@pytest.mark.parametrize("name", ["components/intent_card.js", "components/turn_views.js", "components/todo_panel.js",
                                  "components/chat_view.js"])
def test_changed_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
