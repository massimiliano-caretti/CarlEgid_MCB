"""
Memory clock of the web chat bar (interface/js/components/memory_clock.js), with a fake engine client and the small
fake DOM of the r11 review:

  - hidden for a new chat; a chat opened shows the countdown (from the engine's seconds_left), the warm dot and the
    tooltip; the countdown ticks locally and reaches "unloaded"; "in use" while a turn runs
  - the chat just opened hands its last context fill to the context meter (none: hidden)
  - the setting off hides it and the engine is not asked; a newer chat wins over a slower, older answer
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

TOUCHED_JS = ["components/memory_clock.js", "components/composer.js", "main.js", "api/engine_client.js",
              "chat_controller.js"]


@needs_node
@pytest.mark.parametrize("name", TOUCHED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_memory_clock_countdown_warm_cold_context_and_setting():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const { MemoryClock, formatLeft, clockParts } = await import("__JS__/components/memory_clock.js");
let clock = 1000000;
const asked = [];
const answers = {
  c1: { enabled: true, busy: false, model: "main:7b", loaded: true, seconds_left: 125, kept: false, warm: true,
        reason: "", reload_tokens: 9800, context: { used: 9800, window: 16384 } },
  c2: { enabled: true, busy: false, model: "main:7b", loaded: true, seconds_left: 1440, kept: false, warm: false,
        reason: "other", reload_tokens: 12345, context: null },
};
const slow = deferred();
const client = { warmState: async (id) => { asked.push(id); if (id === "slow") return slow.p; return answers[id]; } };
const contexts = [];
appState.set({ config: { memory_clock: true }, busy: false, currentConversationId: null });
const root = mount("memory-clock", "span");
const memory = new MemoryClock(client, root, { onContext: (usage) => contexts.push(usage), now: () => clock });
const snap = (label) => ({ label, hidden: root.hidden, text: memory.text.textContent, cls: root.className, title: root.title });
const out = [snap("new chat")];
appState.set({ currentConversationId: "c1" });
await tick();
out.push(snap("opened"));
clock += 66000; memory.render();
out.push(snap("ticked"));
clock += 60000; memory.render();
out.push(snap("expired"));
appState.set({ busy: true });
out.push(snap("busy"));
appState.set({ busy: false });
appState.set({ currentConversationId: "c2" });
await tick();
out.push(snap("cold chat"));
// A slower answer for an older chat never wins
appState.set({ currentConversationId: "slow" });
appState.set({ currentConversationId: "c1" });
await tick();
slow.resolve(answers.c2);
await tick();
out.push(snap("newer wins"));
appState.set({ config: { memory_clock: false } });
const before = asked.length;
appState.set({ currentConversationId: "c2" });
await tick();
out.push(snap("off"));
console.log(JSON.stringify({ out, contexts, asked: asked.length - before, left: [formatLeft(59.9), formatLeft(1440)],
  kept: clockParts({ loaded: true, kept: true, warm: true, model: "m" }, null).label,
  unknown: clockParts({ loaded: null, model: "m" }, null).level }));
""")
    by = {s["label"]: s for s in out["out"]}
    assert not by["new chat"]["hidden"] and by["new chat"]["text"] == "0m"     # always in the row (2026-11-16)
    opened = by["opened"]
    assert not opened["hidden"] and opened["text"] == "2m" and "warm" in opened["cls"]
    assert "Model in memory: 2 min" in opened["title"] and "Chat warm: fast reply" in opened["title"]
    assert by["ticked"]["text"] == "59s"
    assert by["expired"]["text"] == "unloaded" and "unloaded" in by["expired"]["cls"]
    assert by["expired"]["hidden"] is False             # shown also "unloaded" (the owner, 2026-11-16, evening)
    assert "Model unloaded — the next message reloads it" in by["expired"]["title"]
    assert "cold" in by["expired"]["cls"]
    assert by["busy"]["text"] == "in use"
    cold = by["cold chat"]
    assert cold["text"] == "24m" and "cold" in cold["cls"] and "loaded" in cold["cls"]
    # the number is formatted for the browser's locale (12,345 / 12.345 / 12 345)
    assert re.search(r"Chat cold: the conversation will be re-read \(~12\D?345 tokens\)", cold["title"])
    assert by["newer wins"]["text"] == "2m"
    assert by["off"]["hidden"] and out["asked"] == 0
    # The meter: c1's fill, then c2 has none (hidden), then c1 again
    assert out["contexts"][0] == {"used": 9800, "window": 16384} and out["contexts"][1] is None
    assert out["left"] == ["59 s", "24 min"] and out["kept"] == "loaded" and out["unknown"] == "unknown"
