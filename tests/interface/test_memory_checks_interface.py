"""
SG-8 in the memory panel (interface/js/components/memory_checks.js, memory_panel.js): a memory naming something no
longer true shows a "Stale" badge with the translated reasons and Update / Delete / Ignore; Delete and Ignore call
the engine only on the user's click; an ignored check or no check shows nothing.
"""

from __future__ import annotations

from tests.interface.test_review_interface import needs_node, run_node


@needs_node
def test_a_stale_memory_offers_update_delete_and_ignore():
    out = run_node("""
const { MemoryPanel } = await import("__JS__/components/memory_panel.js");
const calls = [];
const client = {
  deleteMemory: async (id) => { calls.push(["delete", id]); },
  ignoreMemoryCheck: async (id) => { calls.push(["ignore", id]); return { hash: "h" }; },
};
const panel = new MemoryPanel(client);
const edited = [];
panel.editMemory = (memory) => edited.push(memory.id);
let refreshed = 0;
const refresh = () => { refreshed += 1; };
const memory = { id: "m1", type: "project", name: "build", description: "build", content: "In /x/old.sh",
                 updated_at: new Date().toISOString(), use_count: 1, confirmed: 1 };
const check = { hash: "h", ignored: false, unchecked: [], stale: [
  { kind: "file", ref: "/x/old.sh", status: "stale", code: "file_missing", params: {} },
  { kind: "setting", ref: "memory.recall_top_k", status: "stale", code: "setting_changed", params: { value: "8" } }] };
const item = panel.memoryItem(memory, refresh, null, check);
const nodes = walk(item);
const badge = nodes.find((n) => n.matches?.("span.stale"));
const reasons = nodes.filter((n) => n.tagName === "LI").map((n) => n.textContent);
const before = calls.length;
buttonWithText(item, "Update").click();
buttonWithText(item, "Ignore").click();
await tick(); await tick();
buttonWithText(item, "Delete").click();
await tick(); await tick();
const quiet = [panel.memoryItem(memory, refresh, null, { ...check, ignored: true }), panel.memoryItem(memory, refresh, null, null)]
  .map((node) => walk(node).some((n) => n.matches?.("span.stale") || n.matches?.("div.memory-stale")));
console.log(JSON.stringify({ badge: badge?.textContent, title: badge?.title || badge?.getAttribute("title"), reasons, before, calls, edited, refreshed,
  attention: item.matches("div.needs-decision"), quiet }));
""")
    assert out["badge"] == "Stale" and out["reasons"] == ["/x/old.sh: no longer exists",
                                                          "memory.recall_top_k: the setting is now 8"]
    assert out["title"] == "\n".join(out["reasons"]) and out["attention"] is True
    assert out["before"] == 0                                   # nothing happens before a click
    assert out["edited"] == ["m1"] and out["calls"] == [["ignore", "m1"], ["delete", "m1"]] and out["refreshed"] == 2
    assert out["quiet"] == [False, False]


@needs_node
def test_check_again_asks_a_fresh_check():
    out = run_node("""
const { MemoryPanel } = await import("__JS__/components/memory_panel.js");
const asked = [];
const client = {
  memories: async () => [{ id: "m1", type: "user", name: "a", description: "a", content: "In /x/old.sh", use_count: 0,
                           updated_at: new Date().toISOString(), confirmed: 1 }],
  proposals: async () => [],
  ruleHooks: async () => null,
  memoryChecks: async (fresh) => { asked.push(fresh); return { checked: true, memories: {} }; },
};
const panel = new MemoryPanel(client);
panel.currentTab = "memories";
const body = document.createElement("div"), footer = document.createElement("div");
await panel.renderMemories(body, footer, "memories");
buttonWithText(footer, "Check again").click();
await tick(); await tick();
console.log(JSON.stringify({ asked }));
""")
    assert out["asked"] == [False, True]
