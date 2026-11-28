"""
"Your status line script" in the web status bar (components/status_line_script.js), node with fakes:

  - asked when the chat changes and at the end of every turn, with the model, the context and the time of the turn;
    only while the item is chosen in the status line; shown only when the engine says a script is configured;
  - not configured: nothing shown and no periodic asking; configured: refreshed every interval_s while visible;
  - an error shows nothing; the text is a text node (never HTML).
"""

from __future__ import annotations

from tests.interface.test_slash_menu import needs_node, run_node

SCRIPT = """
globalThis.localStorage = { getItem: () => null, setItem() {} };
const { appState } = await import("__JS__/state/app_state.js");
const status = await import("__JS__/components/status_bar.js");
const { startScriptStatus } = await import("__JS__/components/status_line_script.js");
const r = {};
const asked = [];
let answer = { configured: false, text: "", interval_s: 0 };
const client = { statusLine: async (body) => { asked.push(body); if (answer === "boom") throw new Error("x"); return answer; } };
const intervals = [];
const timers = { setInterval: (fn, ms) => { intervals.push(ms); return { fn }; }, clearInterval: () => intervals.push("cleared"),
  visible: () => true };
const script = startScriptStatus(client, status.registerStatusItem, timers);
const flush = () => new Promise((resolve) => setTimeout(resolve, 5));
const shown = () => status.statusParts(["script"], {}).map((p) => p.text);
appState.set({ currentConversationId: "c1" });
await flush();
r.notChosen = asked.length;
appState.setPreference("statusLine", ["script", "model"]);
await flush();
r.unconfigured = [asked.length, shown(), intervals.length];
r.label = status.statusItems().find((entry) => entry.id === "script")?.label;
answer = { configured: true, text: "main · 42%", interval_s: 30 };
script.observe({ type: "message_start", model: "qwen3:8b" });
script.observe({ type: "context_usage", used: 4096, window: 16384 });
script.observe({ type: "activity", phase: "running", elapsed_s: 3 });
const before = asked.length;
script.observe({ type: "activity", phase: "done", turn: { elapsed_s: 12 } });
await flush();
r.turnEnd = [asked.length - before, asked[asked.length - 1], shown(), [...intervals]];
answer = "boom";
await script.ask();
r.error = shown();
appState.set({ currentConversationId: "c2" });
await flush();
r.chatChange = asked[asked.length - 1].conversation_id;
console.log(JSON.stringify(r));
"""


@needs_node
def test_script_status_item():
    out = run_node(SCRIPT)
    assert out["notChosen"] == 0                                    # not in the status line: never asked
    assert out["unconfigured"] == [1, [], 0]
    assert out["label"] == "Your status line script"
    count, body, shown, intervals = out["turnEnd"]
    assert count == 1 and shown == ["main · 42%"]
    assert body == {"conversation_id": "c1", "model": "qwen3:8b", "context_used": 4096, "context_window": 16384,
                    "seconds": 12, "last_seconds": 12, "effort": "auto"}
    assert intervals == [30000]
    assert out["error"] == []
    assert out["chatChange"] == "c2"                                # and the periodic asking of c1 stopped
