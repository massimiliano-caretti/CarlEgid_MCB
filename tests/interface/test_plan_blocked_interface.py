"""
"Plan first is on" in the web interface (interface/js/components/plan_blocked.js): a tool_result the chat's plan mode
refused (blocked "plan_mode") puts one card in the answer; "Turn off and go on" switches the mode, stops the plan
turn and sends the request again; "Stay" only closes the card; outside plan mode nothing is shown. Live case
2026-11-17 (chat 00000000): every change refused, nothing on screen said why.
"""

from __future__ import annotations

from tests.interface.test_review_interface import needs_node, run_node


@needs_node
def test_the_card_offers_to_leave_plan_mode_and_goes_on_only_on_a_click():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const M = await import("__JS__/components/permission_mode.js");
const P = await import("__JS__/components/plan_blocked.js");
appState.set({ config: { access: { owner: true } }, busy: true });
M.setMode("plan");
const calls = [];
const host = { stop: async () => { calls.push("stop"); appState.set({ busy: false }); },
  waitUntilIdle: async () => { calls.push("idle"); }, send: async (body) => { calls.push(["send", body.text, M.modeOf()]); } };
const turn = { body: document.createElement("div") };
const first = P.offerPlanExit(host, turn);
const second = P.offerPlanExit(host, turn);                 // once per answer
const buttons = walk(first).filter((n) => n.tagName === "BUTTON").map((b) => b.textContent);
const modeBefore = M.modeOf();
walk(first).find((n) => n.tagName === "BUTTON" && n.textContent.includes("accept edits")).click();
await new Promise((resolve) => setTimeout(resolve, 0));
const cardsAfter = turn.body.querySelectorAll(".plan-blocked-card").length;
const outside = P.offerPlanExit(host, { body: document.createElement("div") });   // no longer in plan mode
M.setMode("plan");
const stayTurn = { body: document.createElement("div") };
const stay = P.offerPlanExit(host, stayTurn);
walk(stay).find((n) => n.tagName === "BUTTON" && n.textContent.startsWith("Stay")).click();
appState.set({ config: { access: { owner: false } } });
const network = walk(P.offerPlanExit(host, { body: document.createElement("div") })).filter((n) => n.tagName === "BUTTON").length;
console.log(JSON.stringify({ second, buttons, modeBefore, calls, cardsAfter, outside, stayMode: M.modeOf(),
  stayCards: stayTurn.body.querySelectorAll(".plan-blocked-card").length, network }));
""")
    assert out["second"] is None and out["modeBefore"] == "plan"
    assert out["buttons"] == ["Turn off and go on (accept edits)", "Turn off and go on (ask first)", "Stay in Plan first"]
    assert out["calls"][:2] == ["stop", "idle"]
    assert out["calls"][2][0] == "send" and out["calls"][2][1].startswith("Plan first is off now")
    assert out["calls"][2][2] == "accept_edits"
    assert out["cardsAfter"] == 0 and out["outside"] is None
    assert out["stayMode"] == "plan" and out["stayCards"] == 0
    assert out["network"] == 2                               # a network user has no Accept edits
