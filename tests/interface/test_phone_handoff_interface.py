"""
"Continue on the phone" in the web interface (RG-10, interface/js/components/phone_handoff.js):
  - switch off (the configuration's continue_on_phone false): no menu entry and not one request;
  - on: the chat menu offers "Continue on the phone", then "Back to the PC only" once bound; while the chat on screen
    is bound, a turn started on the phone (GET .../busy says busy) is followed live through the
    "carlegid:turn-elsewhere" event that chat_controller.js answers with reattachIfBusy; nothing is asked while a turn is
    already followed, and once the bind ends the watch stops.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

SETUP = """
const ticks = [];
globalThis.setInterval = (fn) => { ticks.push(fn); return ticks.length; };
globalThis.clearInterval = (id) => { if (id) ticks[id - 1] = null; };
const beat = async () => { for (const fn of ticks) if (fn) await fn(); };
const followed = [];
window.dispatchEvent = (event) => { followed.push(event.type + " " + event.detail.conversationId); return true; };
mount("toast-layer");
const { appState } = await import("__JS__/state/app_state.js");
const asked = [];
let busy = false;
let bound = false;
const client = {
  phoneHandoff: async (id) => { asked.push("status " + id); return { available: true, bound, watching: false, link: "" }; },
  setPhoneHandoff: async (id, on) => { asked.push((on ? "bind " : "release ") + id); bound = on;
    return { available: true, bound: on, watching: on, link: "" }; },
  busy: async (id) => { asked.push("busy " + id); return { busy }; },
};
const phone = await import("__JS__/components/phone_handoff.js");
const action = (label, icon, handler) => ({ label, icon, handler });
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
"""


@needs_node
def test_javascript_syntax():
    for name in ("components/phone_handoff.js", "components/sidebar.js", "components/app_shell.js", "chat_controller.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr


@needs_node
def test_switch_off_offers_nothing_and_asks_nothing():
    out = run_node(SETUP + """
appState.set({ config: { continue_on_phone: false }, currentConversationId: "c1" });
phone.startPhoneHandoff(client);
appState.set({ currentConversationId: "c2" });
await settle();
await beat();
console.log(JSON.stringify({ entry: phone.phoneMenuAction(client, { id: "c2" }, action), asked, ticks: ticks.length }));
""")
    assert out == {"entry": None, "asked": [], "ticks": 0}


@needs_node
def test_bound_chat_follows_a_turn_started_on_the_phone_until_the_bind_ends():
    out = run_node(SETUP + """
appState.set({ config: { continue_on_phone: true }, currentConversationId: "c1", busy: false });
phone.startPhoneHandoff(client);
await settle();
const first = phone.phoneMenuAction(client, { id: "c1" }, action);
const temporary = phone.phoneMenuAction(client, { id: "c1", temporary: true }, action);
await first.handler();
const second = phone.phoneMenuAction(client, { id: "c1" }, action);
await beat();                                   // nothing runs: nothing followed
busy = true;
appState.set({ busy: true });
await beat();                                   // a turn followed already: not even asked
appState.set({ busy: false });
await beat();                                   // the reply written on the phone: followed live
await second.handler();                         // Back to the PC only
const live = ticks.filter(Boolean).length;
console.log(JSON.stringify({ first: first.label, second: second.label, temporary, asked, followed, live }));
""")
    assert out["first"] == "Continue on the phone" and out["second"] == "Back to the PC only" and out["temporary"] is None
    assert out["asked"] == ["status c1", "bind c1", "busy c1", "busy c1", "release c1"]
    assert out["followed"] == ["carlegid:turn-elsewhere c1"] and out["live"] == 0
