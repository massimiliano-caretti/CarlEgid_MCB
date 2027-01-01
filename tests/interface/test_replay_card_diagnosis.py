"""
From a diagnosis to a regression case (EV-2) in the chat page: the "diagnosis" card (replay_card_diagnosis.js), in node
with the fake DOM and engine client of test_artifacts_interface.py:

  - nothing of it loads at start-up (a lazy card of turn_views.js); the chat bar (composer) is not touched; its
    translations live in the replay page catalog, in every interface language;
  - the card shows the cause class, "supported" / "uncertain" and the evidence, and calls nothing by itself;
  - "Pin as a regression case" sends SG-4's pin of the DIAGNOSED turn with expect "better", the note and the set.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_research_plan_card import module_graph

ROOT = Path(__file__).resolve().parents[2]
CARD = {"id": "d1", "kind": "diagnosis", "chat_id": "old chat", "message_id": "m1", "turn": 2,
        "request": "Send the weekly report by e-mail", "cause": "tool_failure", "causation": "supported",
        "evidence": ['- failed, not fixed: send_email call 1: "SMTP connection timed out"'], "also": []}


def test_nothing_loads_at_start_up_and_every_language_has_its_strings():
    assert not [name for name in module_graph() if "replay_card_diagnosis" in name]
    views = (ROOT / "interface" / "js" / "components" / "turn_views.js").read_text(encoding="utf-8")
    assert re.search(r'diagnosis: \["div\.scratch-card\.diagnosis-card", \(\) => import\("\./replay_card_diagnosis\.js"\)',
                     views)
    source = (ROOT / "interface" / "js" / "components" / "replay_card_diagnosis.js").read_text(encoding="utf-8")
    assert "composer" not in source
    codes = sorted(p.stem for p in (ROOT / "interface" / "i18n").glob("*.json") if p.stem != "keys")
    for code in codes:
        page = json.loads((ROOT / "interface" / "i18n" / "pages" / "replay" / f"{code}.json").read_text(encoding="utf-8"))
        assert {"Pin as a regression case", "Tool failure", "uncertain: the evidence does not settle it"} <= set(page)


@needs_node
def test_the_card_shows_the_cause_and_pins_only_on_the_click():
    out = run_node(f"""
const {{ fillCard }} = await import("__JS__/components/replay_card_diagnosis.js");
const client = fakeClient({{ "/api/chat/old%20chat/turns/m1/pin": {{ cases: [], last: {{}} }} }});
const box = new FakeNode("div");
await fillCard(box, {json.dumps(CARD)}, client);
const before = client.calls.length;
await buttonsNamed(box, "Pin as a regression case")[0].click();
await tick();
const uncertain = new FakeNode("div");
await fillCard(uncertain, {{ ...{json.dumps(CARD)}, cause: "capability_unavailable", causation: "uncertain",
  also: ["wrong_answer"] }}, client);
console.log(JSON.stringify({{ before, text: box.textContent, other: uncertain.textContent,
  calls: client.calls.map((c) => [c.method, c.path, c.body]) }}));
""")
    assert out["before"] == 0                                             # showing the card pins nothing
    assert "Likely cause: Tool failure" in out["text"] and "supported by the evidence" in out["text"]
    assert "SMTP connection timed out" in out["text"] and "Turn 2: Send the weekly report by e-mail" in out["text"]
    assert out["calls"] == [["POST", "/api/chat/old%20chat/turns/m1/pin",
                             {"expect": "better", "note": "Diagnosed: Tool failure (supported)", "set": "regression"}]]
    assert "Capability unavailable" in out["other"] and "uncertain: the evidence does not settle it" in out["other"]
    assert "Also evidence of: Wrong answer" in out["other"]
