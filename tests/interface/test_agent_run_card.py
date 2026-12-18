"""
The card of a sub-agent run (interface/js/components/agent_run_card.js) in node with the fake DOM and engine client of
test_artifacts_interface.py:

  - nothing of it loads at start-up: turn_views.js imports it when a chat first shows an "agent_run" card; the chat
    bar (composer) is not touched by it;
  - a run at work shows a field: Enter sends the text to POST /api/chat/{id}/runs/{run}/message and the card says the
    agent reads it at its next step;
  - a run that has ended (or waits for an answer) takes nothing: the card says so and "Send it in the chat" hands the
    text to the chat as its next message (onChoice), never lost.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_research_plan_card import module_graph

ROOT = Path(__file__).resolve().parents[2]
CARD = r"""
FakeNode.prototype.contains = function (node) { return walk(this).includes(node); };
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const FILE = { id: "r1", kind: "agent_run", conversation_id: "chat 1", run: "researcher-1", agent: "researcher", label: "Researcher" };
const chosen = [];
const { fillCard } = await import("__JS__/components/agent_run_card.js");
const box = new FakeNode("div");
const input = () => walk(box).find((n) => n.tagName === "input");
"""


def test_nothing_of_the_card_loads_at_start_up_and_the_composer_is_untouched():
    assert not [name for name in module_graph() if "agent_run_card" in name]
    views = (ROOT / "interface" / "js" / "components" / "turn_views.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./agent_run_card\.js"\)', views) and 'from "./agent_run_card' not in views
    card = (ROOT / "interface" / "js" / "components" / "agent_run_card.js").read_text(encoding="utf-8")
    assert "composer" not in card.replace("never touched", "")


@needs_node
def test_a_run_at_work_takes_a_message():
    out = run_node(CARD + """
const client = fakeClient({ "/api/chat/chat%201/runs/researcher-1/message": { status: "queued", run: "researcher-1", agent: "researcher" },
  "/api/chat/chat%201/runs/researcher-1": { run: "researcher-1", state: "running", agent: "researcher", queued: 0, delivered: 0 } });
fillCard(box, FILE, client, (text) => chosen.push(text));
await tick(); await tick();
const field = !!input();
input().value = "  also check the tests  "; await input().dispatch("keydown", { key: "Enter" });
await tick(); await tick();
console.log(JSON.stringify({ field, calls: client.calls.map((c) => [c.method, c.path, c.body]), chosen,
  text: box.textContent }));
""")
    assert out["field"] is True and out["chosen"] == []
    assert ["POST", "/api/chat/chat%201/runs/researcher-1/message", {"text": "also check the tests"}] in out["calls"]
    assert "Agent Researcher" in out["text"] and "still working" in out["text"]
    assert "Sent: the agent reads it at its next step." in out["text"]


@needs_node
def test_an_ended_run_hands_the_message_to_the_chat():
    out = run_node(CARD + """
let state = "running";
const client = fakeClient({
  "/api/chat/chat%201/runs/researcher-1/message": () => ({ status: "finished", run: "researcher-1", agent: "researcher",
    text: "also check the tests (For the agent run researcher-1 of researcher: continue that run with delegate_task continue=researcher-1.)" }),
  "/api/chat/chat%201/runs/researcher-1": () => ({ run: "researcher-1", state, agent: "researcher", queued: 0, delivered: 0 }) });
fillCard(box, FILE, client, (text) => chosen.push(text));
await tick(); await tick();
input().value = "also check the tests"; await buttonsNamed(box, "Send")[0].click();
await tick(); await tick();
const noField = !input();
const notice = box.textContent.includes("The agent has already finished: send your message in the chat to continue it.");
await buttonsNamed(box, "Send it in the chat")[0].click();
console.log(JSON.stringify({ noField, notice, chosen, chip: buttonsNamed(box, "Send it in the chat").length }));
""")
    assert out["noField"] is True and out["notice"] is True and out["chip"] == 0
    assert out["chosen"] == ["also check the tests (For the agent run researcher-1 of researcher: continue that run "
                             "with delegate_task continue=researcher-1.)"]


@needs_node
def test_the_chat_draws_the_card_on_demand():
    out = run_node("""
FakeNode.prototype.contains = function (node) { return walk(this).includes(node); };
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const client = fakeClient({ "/api/chat/c/runs/x": { run: "x", state: "finished", agent: "coder" } });
const box = renderAttachment({ id: "x", kind: "agent_run", conversation_id: "c", run: "x", agent: "coder", label: "Coder" }, client);
const empty = box.children.length;
for (let i = 0; i < 6; i += 1) await tick();
console.log(JSON.stringify({ empty, cls: box.className, text: box.textContent }));
""")
    assert out["empty"] == 0 and out["cls"] == "agent-run-card"
    assert "Agent Coder" in out["text"] and "finished" in out["text"]
