"""
UNS-14: the research plan card (interface/js/components/research_plan_card.js) in node with the fake DOM and engine
client of test_artifacts_interface.py:

  - nothing of it loads at start-up (the index's static module graph, the start-up catalog): turn_views.js imports it
    when a chat first shows a "research_plan" card;
  - "Run as it is" sends the plan exactly as proposed in one click; "Run this plan" stays off until something changes
    and sends the edited plan (searches edited, moved, removed, added; depth; sites), after saving the sites as the
    user's defaults when asked; "Plan again" asks for a new plan; Enter and Alt+Up / Alt+Down work in a search field;
  - the chat request carries `research` only when a card or "/research" sends one (every other request unchanged).
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
CARD = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const FILE = { id: "card1", kind: "research_plan", question: "Why is the sky blue?", queries: ["rayleigh scattering", "sky colour physics"],
  depth: "normal", allow_sites: [], block_sites: ["spam.example"], engine_blocked: ["ads.example"], status: "pending" };
const sent = [];
document.addEventListener("carlegid:research", (event) => sent.push(event.detail));
const { fillCard } = await import("__JS__/components/research_plan_card.js");
const box = new FakeNode("div");
const client = fakeClient({});
await fillCard(box, FILE, client);
const inputs = () => walk(box).filter((n) => n.tagName === "input" && n.className.includes("research-query-input"));
const button = (name) => buttonsNamed(box, name)[0];
const queries = () => inputs().map((n) => n.value);
"""


def module_graph():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server.module_graph(ROOT / "interface", "js/main.js")


def test_nothing_of_the_card_loads_at_start_up():
    assert not [name for name in module_graph() if "research_plan" in name]
    views = (ROOT / "interface" / "js" / "components" / "turn_views.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./research_plan_card\.js"\)', views) and 'from "./research_plan_card' not in views
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "research_plan" / "it.json").read_text(encoding="utf-8"))
    assert "Run as it is" in page and not set(page) & set(start_up)


def test_the_request_carries_research_only_when_sent():
    controller = (ROOT / "interface" / "js" / "chat_controller.js").read_text(encoding="utf-8")
    assert "...(research ? { research } : {})," in controller
    commands = (ROOT / "interface" / "js" / "components" / "slash_commands.js").read_text(encoding="utf-8")
    assert 'controller.send({ text: question.trim(), research: { step: "plan" } })' in commands


@needs_node
def test_run_as_it_is_sends_the_proposed_plan_in_one_click():
    out = run_node(CARD + """
const editedOff = button("Run this plan").disabled;
await button("Run as it is").click(); await tick();
console.log(JSON.stringify({ editedOff, sent, calls: client.calls.length, queries: queries(),
  text: box.textContent.includes("Always blocked here: ads.example"), status: box.textContent.includes("Running...") }));
""")
    assert out["editedOff"] is True and out["calls"] == 0 and out["text"] and out["status"]
    assert out["queries"] == ["rayleigh scattering", "sky colour physics"]
    assert out["sent"] == [{"text": "Why is the sky blue?", "research": {
        "step": "run", "question": "Why is the sky blue?", "queries": ["rayleigh scattering", "sky colour physics"],
        "depth": "normal", "allow_sites": [], "block_sites": ["spam.example"], "edited": False, "card_id": "card1"}}]


@needs_node
def test_an_edited_plan_with_saved_sites():
    out = run_node(CARD + """
inputs()[0].value = "rayleigh scattering wavelength"; await inputs()[0].dispatch("input");
await buttonsNamed(box, "Move up")[1].click();                 // the second search goes first
await button("Add a search").click();
inputs()[2].value = "  blue light atmosphere  "; await inputs()[2].dispatch("input");
await button("Add a search").click();                          // an empty one: not sent
const [allow, block] = walk(box).filter((n) => n.tagName === "textarea");
allow.value = "science.example, *.edu"; await allow.dispatch("input");
block.value = ""; await block.dispatch("input");
const depth = walk(box).find((n) => n.tagName === "select"); depth.value = "deep"; await depth.dispatch("change");
const save = walk(box).find((n) => n.tagName === "input" && n.attrs.type === "checkbox"); save.checked = true; await save.dispatch("change");
const editedOn = !button("Run this plan").disabled;
await button("Run this plan").click(); await tick();
console.log(JSON.stringify({ editedOn, sent, writes: client.calls.map((c) => [c.method, c.path, c.body]) }));
""")
    assert out["editedOn"] is True
    assert out["writes"] == [["PUT", "/api/research/sites", {"allow": ["science.example", "*.edu"], "block": []}]]
    assert out["sent"][0]["research"] == {
        "step": "run", "question": "Why is the sky blue?",
        "queries": ["sky colour physics", "rayleigh scattering wavelength", "blue light atmosphere"], "depth": "deep",
        "allow_sites": ["science.example", "*.edu"], "block_sites": [], "edited": True, "card_id": "card1"}


@needs_node
def test_remove_keyboard_moves_and_plan_again():
    out = run_node(CARD + """
await inputs()[0].dispatch("keydown", { key: "Enter" });        // a new search below the first one
const afterEnter = queries();
await inputs()[2].dispatch("keydown", { key: "ArrowUp", altKey: true });
const afterMove = queries();
await buttonsNamed(box, "Remove")[0].click();
await buttonsNamed(box, "Remove")[0].click();
const left = queries(); const removeLast = buttonsNamed(box, "Remove")[0]; const lastRemove = removeLast.disabled === true || "disabled" in removeLast.attrs;
await button("Plan again").click();
console.log(JSON.stringify({ afterEnter, afterMove, left, lastRemove, again: sent[0] }))
""")
    assert out["afterEnter"] == ["rayleigh scattering", "", "sky colour physics"]
    assert out["afterMove"] == ["rayleigh scattering", "sky colour physics", ""]
    assert out["left"] == [""] and out["lastRemove"] is True                  # the last search cannot be removed
    assert out["again"] == {"text": "Why is the sky blue?", "research": {"step": "plan", "question": "Why is the sky blue?",
                            "depth": "normal", "allow_sites": [], "block_sites": ["spam.example"]}}


@needs_node
def test_the_chat_draws_the_card_on_demand():
    out = run_node("""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const box = renderAttachment({ id: "c", kind: "research_plan", question: "Q?", queries: ["a"], depth: "deep", status: "ran" }, fakeClient({}));
const empty = box.children.length;
await tick(); await tick(); await tick();
console.log(JSON.stringify({ empty, cls: box.className, text: box.textContent.includes("Research plan") && box.textContent.includes("Ran") }));
""")
    assert out == {"empty": 0, "cls": "research-plan-card", "text": True}
