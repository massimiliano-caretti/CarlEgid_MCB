"""
"/record-workflow" in the web interface (components/workflow_recording.js, proposal_card.js), node with a fake DOM:

  - the first call starts the recording of the open chat, the second stops it and sends the terminal commands typed
    meanwhile; the status line item shows only while the open chat is being recorded;
  - a stop with a proposal reloads the chat (the card appears), without one says nothing was recorded;
  - the recorded_skill card shows its steps, the SKILL.md and where it will be written, and Save confirms it.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = FAKE_DOM + """
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), location: { origin: "x" } };
FakeNode.prototype.remove = function remove() {};
FakeNode.prototype.replaceChildren = function replaceChildren(...nodes) { this.children = []; this.append(...nodes.filter(Boolean)); };
const toastLayer = new FakeNode("div");
Object.assign(document, { addEventListener() {}, getElementById: (id) => (id === "toast-layer" ? toastLayer : null) });
const { appState } = await import("__JS__/state/app_state.js");
const recording = await import("__JS__/components/workflow_recording.js");
const status = await import("__JS__/components/status_bar.js");
const r = {};
const calls = [];
let running = false;
const client = {
  workflowRecording: async (id) => { calls.push(["state", id]); return { recording: running }; },
  startWorkflowRecording: async (id) => { calls.push(["start", id]); running = true; return { recording: true }; },
  stopWorkflowRecording: async (id, terminal) => { calls.push(["stop", id, terminal]); running = false;
    return { recording: false, proposal: r.withProposal ? { id: "p1" } : null }; },
};
appState.set({ currentConversationId: "c1" });
recording.noteTerminalCommand("ignored: not recording");
let reloaded = 0;
r.withProposal = true;
await recording.toggleWorkflowRecording(client, { onProposal: () => reloaded++ });
r.statusOn = status.statusParts(["workflow"], {}).map((p) => p.text);
appState.set({ currentConversationId: "c2" });
r.statusOtherChat = status.statusParts(["workflow"], {}).length;
appState.set({ currentConversationId: "c1" });
recording.noteTerminalCommand("make lint");
recording.noteTerminalCommand("  ");
await recording.toggleWorkflowRecording(client, { onProposal: () => reloaded++ });
r.statusOff = status.statusParts(["workflow"], {}).length;
r.withProposal = false;
await recording.toggleWorkflowRecording(client, {});
await recording.toggleWorkflowRecording(client, {});
r.calls = calls;
r.reloaded = reloaded;
r.toasts = toastLayer.children.map((n) => n.textContent);
appState.set({ currentConversationId: null });
r.noChat = await recording.toggleWorkflowRecording(client, {});

// The proposal card of a recorded workflow
const { renderProposalCard } = await import("__JS__/components/proposal_card.js");
const confirmed = [];
const proposal = { id: "p1", kind: "recorded_skill", status: "pending", text: "fix-date-parser", description: "Recorded workflow: Fix",
  steps: ["Ask: Fix {file_1}", "Edit {file_1}"], skill_md: "---\\nname: fix-date-parser\\n---\\n", target_label: ".agents/skills/fix-date-parser/SKILL.md" };
const cardClient = { proposal: async () => proposal, confirmProposal: async (id, text) => { confirmed.push([id, text]); return { ...proposal, status: "confirmed" }; } };
const card = renderProposalCard({ proposal_id: "p1", proposal_kind: "recorded_skill", text: "fix-date-parser" }, cardClient, () => {});
await new Promise((resolve) => setTimeout(resolve, 10));
const text = card.textContent;
r.card = { title: text.includes("Save this recorded workflow as a skill?"), steps: text.includes("Edit {file_1}"),
  skill: text.includes("name: fix-date-parser"), where: text.includes(".agents/skills/fix-date-parser/SKILL.md") };
const save = walk(card).find((n) => n.tagName === "button" && n.textContent === "Save the skill");
save.click();
await new Promise((resolve) => setTimeout(resolve, 10));
r.confirmed = confirmed;
r.after = card.textContent.includes("Saved");
console.log(JSON.stringify(r));
"""


@needs_node
def test_record_workflow_toggle_status_and_card():
    out = run_node(SCRIPT)
    assert out["calls"] == [["state", "c1"], ["start", "c1"], ["state", "c1"], ["stop", "c1", ["make lint"]],
                            ["state", "c1"], ["start", "c1"], ["state", "c1"], ["stop", "c1", []]]
    assert out["statusOn"] == ["● Recording a workflow"] and out["statusOtherChat"] == 0 and out["statusOff"] == 0
    assert out["reloaded"] == 1
    assert any("Nothing was recorded" in toast for toast in out["toasts"])
    assert out["noChat"] is None
    assert out["card"] == {"title": True, "steps": True, "skill": True, "where": True}
    assert out["confirmed"] == [["p1", None]] and out["after"] is True
