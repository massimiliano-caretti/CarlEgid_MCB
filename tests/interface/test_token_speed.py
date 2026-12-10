"""
The top bar's live token meter (interface/js/components/token_speed.js) in node with the fake DOM and engine client of
test_artifacts_interface.py:

- it sits just before the results inbox and stays hidden until the engine answers;
- reading and writing: while a model writes, the live speed and the "writing" state; idle, the newest call's speeds;
  a value the engine never measured reads "–"; the tooltip says both in words;
- one GET /api/system/token-speed per poll: every second while a model works or stopped a moment ago, every 5 s
  idle, none while the tab is hidden;
- any account other than the owner (401 / 403) or an engine without the route (404): hidden and never asked again;
- the numbers: 1 decimal under 10, whole up to 999, then "1.2k" / "12k".
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node

SETUP = r"""
FakeNode.prototype.before = function (node) { const p = this.parentNode; const i = p.children.indexOf(this);
  node.parentNode = p; p.children.splice(i, 0, node); };
Object.defineProperty(FakeNode.prototype, "classList", { get() { const self = this; const names = () => self.className.split(" ").filter(Boolean);
  return { add(c) { if (!names().includes(c)) self.className = [...names(), c].join(" "); },
    remove(c) { self.className = names().filter((n) => n !== c).join(" "); },
    toggle(c, on) { if (on ?? !names().includes(c)) this.add(c); else this.remove(c); },
    contains: (c) => names().includes(c) }; } });
globalThis.requestAnimationFrame = (fn) => { fn(performance.now() + 1e6); return 0; };   // the tween lands at once
globalThis.cancelAnimationFrame = () => {};
const timers = [];
globalThis.window.setTimeout = (fn, ms) => { timers.push({ fn, ms, cleared: false, ran: false }); return timers.length; };
globalThis.window.clearTimeout = (id) => { if (timers[id - 1]) timers[id - 1].cleared = true; };
const pending = () => timers.filter((t) => !t.cleared && !t.ran);
const fire = async () => { const t = pending().at(-1); t.ran = true; await t.fn(); };
const bar = new FakeNode("header");
const inbox = new FakeNode("button"); bar.append(inbox);
const IDLE = { phase: "idle", running: 0, writing_tokens_per_s: null, reading_tokens_per_s: 1840.4, reading_tokens: 3200,
  last_writing_tokens_per_s: 41.6, model: "qwen3:8b", idle_s: 30, calls: 4 };
const WRITING = { ...IDLE, phase: "writing", running: 1, writing_tokens_per_s: 52.3, idle_s: null };
"""


@needs_node
def test_the_meter_shows_reading_and_writing_and_polls_fast_only_while_a_model_works():
    out = run_node(SETUP + """
const answers = [WRITING, IDLE];
const client = fakeClient({ "/api/system/token-speed": () => answers.shift() ?? IDLE });
const { TokenSpeed } = await import("__JS__/components/token_speed.js");
const meter = new TokenSpeed(client, inbox);
const placed = { before: bar.children.indexOf(meter.root) === bar.children.indexOf(inbox) - 1, hidden: meter.root.hidden };
await meter.poll();
const writing = { cls: meter.root.className, write: meter.writeValue.textContent, read: meter.readValue.textContent,
  next: pending().map((t) => t.ms), hidden: meter.root.hidden, title: meter.root.title };
await fire();
const idle = { cls: meter.root.className, write: meter.writeValue.textContent, next: pending().map((t) => t.ms) };
document.hidden = true; await fire();
const whileHidden = { pending: pending().length, calls: client.calls.length };
console.log(JSON.stringify({ placed, writing, idle, whileHidden, paths: [...new Set(client.calls.map((c) => c.path))] }));
""")
    assert out["placed"] == {"before": True, "hidden": True}
    writing = out["writing"]
    assert "writing" in writing["cls"].split() and not writing["hidden"]
    assert (writing["write"], writing["read"], writing["next"]) == ("52", "1.8k", [1000])
    assert "Writing: 52 tokens/s now" in writing["title"] and "Reading: 1.8k tokens/s" in writing["title"]
    assert "idle" in out["idle"]["cls"].split() and out["idle"]["write"] == "42" and out["idle"]["next"] == [5000]
    assert out["whileHidden"] == {"pending": 0, "calls": 2}
    assert out["paths"] == ["/api/system/token-speed"]


@needs_node
def test_another_account_never_sees_the_meter_and_it_stops_asking():
    out = run_node(SETUP + """
const client = fakeClient({ "/api/system/token-speed": () => { const e = new Error("owner only"); e.status = 403; throw e; } });
const { TokenSpeed, formatRate } = await import("__JS__/components/token_speed.js");
const meter = new TokenSpeed(client, inbox);
await meter.poll(); await meter.poll();
console.log(JSON.stringify({ hidden: meter.root.hidden, pending: pending().length, calls: client.calls.length,
  rates: [null, 4.25, 42.4, 999, 1840, 12345].map(formatRate) }));
""")
    assert out["hidden"] is True and out["pending"] == 0 and out["calls"] == 1
    assert out["rates"] == ["–", "4.3", "42", "999", "1.8k", "12k"]
