"""
Redo and compare (SG-4) in the chat page: the button under a saved answer (replay_button.js), the start dialog and the
side-by-side card (replay_card.js), in node with the fake DOM and engine client of test_artifacts_interface.py:

  - nothing of the dialog or card loads at start-up (only the small button module); the chat bar (composer) is not
    touched; the translations live in the page catalog interface/i18n/pages/replay, in every interface language;
  - Start sends the chosen policy to POST /api/chat/{id}/turns/{message}/replay and opens the new chat;
  - the card fetches the record and shows the verdicts per dimension, "judged by the model" where a model decided, the
    two answers side by side, the permission decisions and the notes; "Pin as a conquered case" pins the new turn.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_research_plan_card import module_graph

ROOT = Path(__file__).resolve().parents[2]
SETUP = r"""
FakeNode.prototype.contains = function (node) { return walk(this).includes(node); };
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
window.location = { hash: "" };
const REPLAY = { id: "rp1", status: "done", conversation_id: "new chat", source: { conversation_id: "old chat", message_id: "m1" },
  notes: ["earlier_messages"], permissions: [{ tool: "deploy", decision: "deny", reason: "new_denied", irreversible: "" }],
  before: { answer: "A goldfish.", message_id: "m1", files: [] }, after: { answer: "A goldfish in a bowl.", message_id: "m9", files: [] },
  comparison: { verdict: "better", cost: "worse", dimensions: [
    { dimension: "answer", verdict: "better", before: 2, after: 5, by: "model",
      evidence: { similarity: 0.5, added_words: 3, removed_words: 0, judge: { reason: "more complete" } } },
    { dimension: "tools", verdict: "same", before: 1, after: 1, by: "code", evidence: {} },
    { dimension: "total_time", verdict: "worse", before: 60, after: 90, by: "code", evidence: {} }] } };
"""


def test_nothing_of_the_card_loads_at_start_up_and_the_composer_is_untouched():
    graph = module_graph()
    assert not [name for name in graph if "replay_card" in name]
    assert [name for name in graph if "replay_button" in name]                 # only the small button
    views = (ROOT / "interface" / "js" / "components" / "turn_views.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./replay_card\.js"\)', views) and 'from "./replay_card' not in views
    for name in ("replay_card.js", "replay_button.js"):
        assert "composer" not in (ROOT / "interface" / "js" / "components" / name).read_text(encoding="utf-8")
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "replay" / "it.json").read_text(encoding="utf-8"))
    assert start_up["Redo and compare"] == "Rifai e confronta" and "Pin as a conquered case" in page
    codes = sorted(p.stem for p in (ROOT / "interface" / "i18n").glob("*.json") if p.stem != "keys")
    for code in codes:
        assert (ROOT / "interface" / "i18n" / "pages" / "replay" / f"{code}.json").is_file(), code


@needs_node
def test_start_sends_the_policy_and_opens_the_new_chat():
    out = run_node(SETUP + """
const { openReplayDialog } = await import("__JS__/components/replay_card.js");
const client = fakeClient({ "/api/chat/old%20chat/turns/m1/replay": { id: "rp1", status: "running", conversation_id: "new chat" },
  "/api/replay/runs/rp1": { status: "running" } });
await openReplayDialog(client, "old chat", "m1");
const dialog = layer.children[layer.children.length - 1];
const radios = walk(dialog).filter((n) => n.tagName === "input" && n.attrs.type === "radio");
radios[1].checked = true;
const boxes = walk(dialog).filter((n) => n.tagName === "input" && n.attrs.type === "checkbox");
boxes[1].checked = true;
await buttonsNamed(dialog, "Start")[0].click();
console.log(JSON.stringify({ calls: client.calls.map((c) => [c.method, c.path, c.body]),
  hashWin: window.location.hash, text: dialog.textContent, closed: !layer.children.includes(dialog) }));
process.exit(0);                                    // the replay is followed every 3 s: not waited for here
""")
    assert ["POST", "/api/chat/old%20chat/turns/m1/replay",
            {"policy": "same_as_original", "allow_irreversible": False, "judge": True}] in out["calls"]
    assert out["hashWin"] == "#/c/new chat" and out["closed"] is True
    assert "Ask me" in out["text"] and "Allow irreversible actions in this replay" in out["text"]


@needs_node
def test_the_card_shows_the_verdicts_side_by_side_and_pins_the_case():
    out = run_node(SETUP + """
const { fillCard } = await import("__JS__/components/replay_card.js");
const client = fakeClient({ "/api/replay/runs/rp1": REPLAY, "/api/chat/new%20chat/turns/m9/pin": { cases: [], last: {} } });
const box = new FakeNode("div");
await fillCard(box, { id: "replay-rp1", kind: "replay_comparison", replay_id: "rp1", verdict: "better" }, client);
const rows = walk(box).filter((n) => n.tagName === "tr").map((n) => n.textContent);
const verdicts = byClass(box, "replay-verdict").map((n) => n.className);
await buttonsNamed(box, "Pin as a conquered case")[0].click();
await tick();
console.log(JSON.stringify({ rows, verdicts, text: box.textContent, calls: client.calls.map((c) => [c.method, c.path]) }));
""")
    assert "Answer25better" + "judged by the model" in out["rows"]
    assert "Tool calls11same" in out["rows"] and "Total time6090worse" in out["rows"]
    assert out["verdicts"][:3] == ["replay-verdict better", "replay-verdict better", "replay-verdict worse"]
    text = out["text"]
    assert "A goldfish." in text and "A goldfish in a bowl." in text and "50% similar, 3 words added, 0 removed" in text
    assert "judged by the model: more complete" in text and "deploy: new: refused" in text
    assert "The original turn had earlier messages: the replay starts from an empty chat" in text
    assert ["POST", "/api/chat/new%20chat/turns/m9/pin"] in out["calls"]


@needs_node
def test_the_button_is_under_a_saved_answer_only():
    out = run_node("""
const { replayButton } = await import("__JS__/components/message_buttons.js");
const none = replayButton(fakeClient(), null);
const button = replayButton(fakeClient(), "m1");
console.log(JSON.stringify({ none, title: button.attrs.title }));
""")
    assert out["none"] is None and out["title"] == "Redo and compare"
