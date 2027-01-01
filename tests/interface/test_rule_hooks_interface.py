"""
Rules that became automatic checks in the web interface (SG-5: components/rule_hooks.js, proposal_card.js,
memory_panel.js), node with a fake DOM:

  - what a hook enforces, in words, for every kind (guards on a command, a folder, a tool, the web; checks; commands);
  - the memory panel's row of a rule: the installed check with when it fired, its switch and Remove; a rule that could
    become one with "Make it a check" (its card takes the row's place); a rule that stays a sentence, with why;
  - the "rule_hook" card: a run hook is never confirmed without the command the user typed; a guard is confirmed as
    it is; a rule confirmed on its card shows the next card when the engine offers one.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = FAKE_DOM + """
FakeNode.prototype.remove = function remove() {};
FakeNode.prototype.replaceChildren = function replaceChildren(...nodes) { this.children = []; this.append(...nodes.filter(Boolean)); };
FakeNode.prototype.focus = function focus() {};
const toastLayer = new FakeNode("div");
Object.assign(document, { addEventListener() {}, getElementById: (id) => (id === "toast-layer" ? toastLayer : null) });
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), location: { origin: "x" } };
const settle = () => new Promise((resolve) => setTimeout(resolve, 10));
const button = (root, text) => walk(root).find((n) => n.tagName === "button" && n.textContent === text);
const r = {};

const { hookSummary, sentenceReason, renderRuleHookRow } = await import("__JS__/components/rule_hooks.js");
r.summaries = [
  hookSummary({ kind: "guard", effect: "ask", target_kind: "command", target: "git push", rules: ["Bash(git push:*)"] }),
  hookSummary({ kind: "guard", effect: "deny", target_kind: "path", target: "data/", rules: ["Edit(data/**)"] }),
  hookSummary({ kind: "guard", effect: "deny", target_kind: "path", target: "secret/", rules: ["Edit(secret/**)", "Read(secret/**)"] }),
  hookSummary({ kind: "guard", effect: "deny", target_kind: "tool", target: "web_search", rules: ["web_search"] }),
  hookSummary({ kind: "guard", effect: "ask", target_kind: "web", target: "web", rules: ["WebSearch", "WebFetch"] }),
  hookSummary({ kind: "check", checks: ["py_type_hints", "py_docstrings"], files: "*.py", folder: "" }),
  hookSummary({ kind: "check", checks: ["text_absent"], text: "console.log", files: "*.js", folder: "src/" }),
  hookSummary({ kind: "run", event: "after_edit", command: "ruff check .", files: "*.py", folder: "" }),
  hookSummary({ kind: "run", event: "before_finish", command: "pytest -q", files: "", folder: "" }),
];
r.reason = sentenceReason("about_answers");

// The memory panel's rows
const calls = [];
const client = {
  switchRuleHook: async (id, on) => { calls.push(["switch", id, on]); },
  removeRuleHook: async (id) => { calls.push(["remove", id]); },
  offerRuleHook: async (id) => { calls.push(["offer", id]); return { id: "p9", kind: "rule_hook", text: "Never sudo." }; },
};
const states = {
  hooks: [{ id: "h1", memory_id: "m1", enabled: true, fired: 3, last_fired_at: 1766000000,
            spec: { kind: "guard", effect: "ask", target_kind: "command", target: "git push", rules: ["Bash(git push:*)"] } }],
  rules: [{ memory_id: "m1", hook_id: "h1" },
          { memory_id: "m2", spec: { kind: "guard", effect: "deny", target_kind: "command", target: "sudo", rules: ["Bash(sudo:*)"] } },
          { memory_id: "m3", spec: null, reason: "about_answers" }],
};
let refreshed = 0, offered = null;
const refresh = () => { refreshed++; };
const installed = renderRuleHookRow(client, { id: "m1" }, states, refresh, () => {});
r.installed = { text: installed.textContent, switchState: walk(installed).find((n) => n.attrs.role === "switch").attrs["aria-checked"] };
walk(installed).find((n) => n.attrs.role === "switch").click();
await settle();
button(installed, "Remove the check").click();
await settle();
const possible = renderRuleHookRow(client, { id: "m2" }, states, refresh, (proposal) => { offered = proposal; });
r.possible = possible.textContent;
button(possible, "Make it a check").click();
await settle();
r.sentence = renderRuleHookRow(client, { id: "m3" }, states, refresh, () => {}).textContent;
r.unknown = renderRuleHookRow(client, { id: "m4" }, states, refresh, () => {});
r.calls = calls;
r.refreshed = refreshed;
r.offered = offered;

// The rule_hook card: a run hook needs the typed command
const { renderProposalCard } = await import("__JS__/components/proposal_card.js");
const confirmed = [];
const runProposal = { id: "p1", kind: "rule_hook", status: "pending", text: "Every time you edit src/, run the tests.",
  spec: { kind: "run", event: "after_edit", command: "", files: "", folder: "src/" } };
const cardClient = {
  proposal: async (id) => (id === "p1" ? runProposal : id === "p2" ? guardProposal : id === "p5" ? guardProposal : ruleProposal),
  confirmProposal: async (id, text) => { confirmed.push([id, text]);
    if (id === "p3") return { ...ruleProposal, status: "confirmed", hook_offer: { id: "p5", kind: "rule_hook", text: "Never sudo." } };
    return { ...(id === "p1" ? runProposal : guardProposal), status: "confirmed" }; },
  dismissProposal: async (id) => ({ ...guardProposal, id, status: "dismissed" }),
};
const guardProposal = { id: "p2", kind: "rule_hook", status: "pending", text: "Never run git push without asking.",
  spec: { kind: "guard", effect: "ask", target_kind: "command", target: "git push", rules: ["Bash(git push:*)"] } };
const ruleProposal = { id: "p3", kind: "rule", status: "pending", text: "Never use sudo." };
const runCard = renderProposalCard({ proposal_id: "p1", proposal_kind: "rule_hook", text: runProposal.text }, cardClient, () => {});
await settle();
r.runCard = runCard.textContent;
button(runCard, "Make it a check").click();
await settle();
r.emptyRefused = { confirmed: confirmed.length, toast: toastLayer.children.map((n) => n.textContent).join(" | ") };
walk(runCard).find((n) => n.tagName === "input").value = "  pytest -q tests ";
button(runCard, "Make it a check").click();
await settle();
r.afterRun = runCard.textContent.includes("Automatic check installed");
const guardCard = renderProposalCard({ proposal_id: "p2", proposal_kind: "rule_hook", text: guardProposal.text }, cardClient, () => {});
await settle();
r.guardCard = { text: guardCard.textContent, input: walk(guardCard).some((n) => n.tagName === "input") };
button(guardCard, "Make it a check").click();
await settle();
const ruleCard = renderProposalCard({ proposal_id: "p3", proposal_kind: "rule", text: ruleProposal.text }, cardClient, () => {});
await settle();
button(ruleCard, "Save as a rule").click();
await settle();
r.nextCard = ruleCard.textContent.includes("Make this rule an automatic check?");
r.confirmed = confirmed;
console.log(JSON.stringify(r));
"""


@needs_node
def test_rule_hooks_in_the_memory_panel_and_the_card():
    out = run_node(SCRIPT)
    assert out["summaries"] == [
        "Asks you before the command git push", "Blocks changes in data/", "Blocks reading and changes in secret/",
        "Blocks the tool web_search", "Asks you before web searches and web pages",
        "Checks every written file (*.py): type hints on every function, a docstring on every function",
        'Checks every written file (*.js in src/): never "console.log"',
        "Runs ruff check . after every edit of *.py",
        "Runs pytest -q before the final answer of a turn that changed files"]
    assert out["reason"] == "It is about how CarlEgid answers or writes: only the model can follow it."
    assert "Automatic check" in out["installed"]["text"] and "Fired 3 times" in out["installed"]["text"]
    assert out["installed"]["switchState"] == "true"
    assert "Can become an automatic check: Blocks the command sudo" in out["possible"]
    assert out["sentence"].startswith("Stays a sentence: It is about how CarlEgid answers")
    assert out["unknown"] is None
    assert out["calls"] == [["switch", "h1", False], ["remove", "h1"], ["offer", "m2"]]
    assert out["refreshed"] == 2 and out["offered"]["id"] == "p9"
    assert "What it will do: Runs … after every edit of the files in src/" in out["runCard"]
    assert "Command to run, exactly as you type it" in out["runCard"]
    assert out["emptyRefused"]["confirmed"] == 0 and "Type the command to run" in out["emptyRefused"]["toast"]
    assert out["afterRun"] is True
    assert "What it will do: Asks you before the command git push" in out["guardCard"]["text"]
    assert out["guardCard"]["input"] is False and "Keep it as a sentence" in out["guardCard"]["text"]
    assert out["confirmed"] == [["p1", "pytest -q tests"], ["p2", None], ["p3", None]]
    assert out["nextCard"] is True
