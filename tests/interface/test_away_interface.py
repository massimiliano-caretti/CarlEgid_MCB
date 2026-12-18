"""
Away mode in the interface (SG-9): interface/js/components/away_banner.js and away_card.js, in node with the fake DOM
and engine client of test_artifacts_interface.py.

  - nothing of it loads at start-up: the app shell (itself loaded on demand) starts the banner, the card is imported
    only when something waits; the banner lives above the chat, outside the chat bar, which neither file touches;
  - away: the banner says so with the count of what waits and "I'm back" switches it off (PUT .../away);
  - back: the return card preselects the recommended answer but sends nothing by itself; a held action has no
    preselected decision, so "Send answers" waits for it; sending posts the answers and decisions and hands the
    engine's message to the chat; "Discard all" sends nothing;
  - the chat menu offers the switch.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_research_plan_card import module_graph

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js"
ITEMS = """[
  { id: "q1", kind: "question", question: "Which environment?", options: [{ label: "production", description: "the real one" },
    { label: "staging", description: "" }], recommended: 0, multi: false, why: "the notes name it", blocks: "the deploy" },
  { id: "p1", kind: "permission", tool: "deploy", summary: "Deploy to production", warning: "", arguments: { target: "production" } },
]"""


def test_nothing_loads_at_start_up_and_the_chat_bar_is_untouched():
    graph = module_graph()
    assert not [name for name in graph if "away_" in name]
    shell = (JS / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert 'from "./away_banner.js"' in shell and "startAwayBanner(sidebar)" in shell
    banner = (JS / "components" / "away_banner.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./away_card\.js"\)', banner) and 'from "./away_card' not in banner
    for name in ("away_banner.js", "away_card.js"):
        assert "composer" not in (JS / "components" / name).read_text(encoding="utf-8").lower()
    page = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert page.index('id="away-banner"') < page.index('id="chat-scroll"') < page.index('class="composer-area"')
    sidebar = (JS / "components" / "sidebar.js").read_text(encoding="utf-8")
    assert "this.handlers.awayAction(conversation, action)" in sidebar


CARD = r"""
const { renderAwayCard } = await import("__JS__/components/away_card.js");
const sent = []; let finished = 0;
"""


@needs_node
def test_the_return_card_preselects_the_recommendation_and_waits_for_every_decision():
    out = run_node(CARD + f"""
const client = fakeClient({{ "/api/chat/c1/away/answers": {{ message: "Which environment? → production\\n✓ Deploy to production", approved: 1, cleared: 2 }} }});
const card = renderAwayCard("c1", {ITEMS}, {{ client, send: (text) => sent.push(text), done: () => {{ finished += 1; }} }});
const send = buttonsNamed(card, "Send answers")[0];
const before = send.disabled;
const chips = walk(card).filter((n) => n.className.includes("choice-chip"));
const preselected = chips.map((n) => n.className.includes("selected"));
await buttonsNamed(card, "Allow")[0].click();
const after = send.disabled;
await send.click(); await tick(); await tick();
console.log(JSON.stringify({{ before, after, preselected, calls: client.calls, sent, finished,
  text: card.textContent }}));
""")
    assert out["before"] is True and out["after"] is False           # the action had to be decided by the user
    assert out["preselected"] == [True, False]
    assert "Why it matters: the notes name it" in out["text"] and "Waiting on it: the deploy" in out["text"]
    assert out["calls"] == [{"path": "/api/chat/c1/away/answers", "method": "POST",
                             "body": {"answers": {"q1": ["production"]}, "decisions": {"p1": True}, "discard": False}}]
    assert out["sent"] == ["Which environment? → production\n✓ Deploy to production"] and out["finished"] == 1


@needs_node
def test_discarding_sends_nothing():
    out = run_node(CARD + f"""
const client = fakeClient({{ "/api/chat/c1/away/answers": {{ message: "", approved: 0, cleared: 2 }} }});
const card = renderAwayCard("c1", {ITEMS}, {{ client, send: (text) => sent.push(text), done: () => {{ finished += 1; }} }});
await buttonsNamed(card, "Discard all")[0].click(); await tick();
console.log(JSON.stringify({{ body: client.calls[0].body, sent, finished }}));
""")
    assert out["body"]["discard"] is True and out["sent"] == [] and out["finished"] == 1


@needs_node
def test_the_banner_says_away_and_i_am_back_switches_it_off():
    out = run_node("""
byId["away-banner"] = new FakeNode("div");
let away = true;
const client = fakeClient({ "/api/chat/c1/away": (path, options) => {
  if (options.method === "PUT") away = options.body.away;
  return { away, since: "2026-12-18T10:00:00Z", via: "phrase", items: away ? [{ id: "p1", kind: "permission", summary: "Deploy" }] : [] };
} });
const { appState } = await import("__JS__/state/app_state.js");
const banner = await import("__JS__/components/away_banner.js");
const sidebar = { client, handlers: {} };
banner.startAwayBanner(sidebar);
appState.set({ currentConversationId: "c1" });
await tick(); await tick();
const box = byId["away-banner"];
const shown = { hidden: box.hidden, text: box.textContent };
const menu = sidebar.handlers.awayAction({ id: "c1" }, (label) => label);
await buttonsNamed(box, "I'm back")[0].click(); await tick(); await tick();
console.log(JSON.stringify({ shown, menu, after: { hidden: box.hidden, text: box.textContent },
  puts: client.calls.filter((c) => c.method === "PUT").map((c) => c.body) }));
""")
    assert out["shown"]["hidden"] is False and "Away mode" in out["shown"]["text"]
    assert "1 waiting" in out["shown"]["text"] and "I'm back" in out["shown"]["text"]
    assert out["menu"] == "I'm back" and out["puts"] == [{"away": False}]
    assert out["after"]["hidden"] is True and out["after"]["text"] == ""
