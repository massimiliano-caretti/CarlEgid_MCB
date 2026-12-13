"""
The chat <-> artifact integration in the interface (artifact_chat_chip.js, artifact_apply.js, artifact_viewer.js
showLatest), in node with the fake DOM of test_artifacts_interface.py:
  - the chip follows the viewer's event: shown for the user's own artifact only, "×" takes it off; fields() sends the
    artifact id with each message and the selection once;
  - a selection notice puts the quote at the start of the message box;
  - an answer with ONE code block of the source's language and no artifact card gets "Apply to the Applice" (or "to
    the document"... by its kind), which
    publishes it on the version read (never on its own); two blocks, another language or a card: nothing offered;
  - a new version published live moves the open viewer to it with "Updated to v4".
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node


@needs_node
def test_the_chip_follows_the_panel_and_carries_the_id_and_the_selection():
    out = run_node("""
const { mountArtifactChip, selectionQuote, VIEWER_EVENT, SELECTION_EVENT } = await import("__JS__/components/artifact_chat_chip.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ user: { id: "u1" } });
const composer = { textarea: { value: "make it shorter" }, setText(text) { this.textarea.value = text; }, updateButtons() {} };
const chip = mountArtifactChip(composer);
const send = (artifact) => window.dispatchEvent(new CustomEvent(VIEWER_EVENT, { detail: { client: null, artifact } }));
const states = [];
send({ id: "a1", title: "Plan", kind: "document", user_id: "u1" });
states.push([chip.element.hidden, chip.element.textContent, chip.id()]);
send({ id: "s1", title: "Theirs", kind: "page", shared_with_me: true });
states.push([chip.element.hidden, chip.id()]);
send({ id: "a2", title: "Other", kind: "page", user_id: "u2" });
states.push([chip.element.hidden, chip.id()]);
send({ id: "a1", title: "Plan", kind: "document", user_id: "u1" });
await byClass(chip.element, "composer-artifact-chip-remove")[0].click();
states.push([chip.element.hidden, chip.id(), JSON.stringify(chip.fields())]);
window.dispatchEvent(new CustomEvent(SELECTION_EVENT, { detail: { artifact: { id: "a1" }, text: "Growth  of\\n 20%" } }));
await tick(); await tick();
const box = composer.textarea.value;
const first = chip.fields(), second = chip.fields();
send({});
const closed = [chip.element.hidden, JSON.stringify(chip.fields())];
console.log(JSON.stringify({ states, box, first, second, closed, long: selectionQuote("x".repeat(900)).length, empty: selectionQuote("  ") }));
""")
    assert out["states"][0] == [False, "Plan", "a1"]
    assert out["states"][1] == [True, None] and out["states"][2] == [True, None]       # shared with me / another's
    assert out["states"][3] == [True, None, "{}"]                                       # removed: nothing sent
    assert out["box"] == "At this point: «Growth of 20%» make it shorter"
    assert out["first"] == {"artifact_id": "a1", "artifact_selection": "Growth  of\n 20%"}
    assert out["second"] == {"artifact_id": "a1"} and out["closed"] == [True, "{}"]
    assert out["long"] < 650 and out["empty"] == ""


@needs_node
def test_one_code_block_of_the_source_language_is_offered_and_applied_on_click():
    out = run_node("""
const { applicableBlock, languagesFor, offerApply } = await import("__JS__/components/artifact_apply.js");
const answer = (blocks, card = null) => {
  const turn = document.createElement("div"); turn.className = "turn turn-assistant";
  for (const [language, code] of blocks) {
    const block = document.createElement("div"); block.className = "code-block";
    const header = document.createElement("div"); header.className = "code-block-header";
    const name = document.createElement("span"); name.textContent = language;
    const actions = document.createElement("div"); actions.className = "code-block-actions";
    header.append(name, actions);
    const pre = document.createElement("pre"); const code_ = document.createElement("code"); code_.textContent = code;
    pre.append(code_); block.append(header, pre); turn.append(block);
  }
  if (card) { const node = document.createElement("div"); node.className = "artifact-card"; node.setAttribute("data-artifact-id", card); turn.append(node); }
  return turn;
};
const md = languagesFor("index.md");
const checks = {
  one: Boolean(applicableBlock(answer([["markdown", "# New plan"]]), "a1", md)),
  two: Boolean(applicableBlock(answer([["markdown", "# A"], ["markdown", "# B"]]), "a1", md)),
  other: Boolean(applicableBlock(answer([["python", "print(1)"]]), "a1", md)),
  published: Boolean(applicableBlock(answer([["markdown", "# New"]], "a1"), "a1", md)),
  html: Boolean(applicableBlock(answer([["html", "<h1>x</h1>"]]), "a1", languagesFor("index.html"))),
  anyCode: Boolean(applicableBlock(answer([["rust", "fn main() {}"]]), "a1", languagesFor("main.rs"))),
  empty: Boolean(applicableBlock(answer([["markdown", "   "]]), "a1", md)),
};
const client = fakeClient({ "/api/artifacts/a1": { id: "a1", current_version: 4 } });
const turn = answer([["md", "# New plan"]]);
const found = applicableBlock(turn, "a1", md);
const button = offerApply(client, { id: "a1" }, found, { path: "index.md", version: 3 });
const before = client.calls.length;
await button.click(); await tick();
console.log(JSON.stringify({ checks, before, put: client.calls.find((c) => c.method === "PUT"), label: button.textContent }));
""")
    assert out["checks"] == {"one": True, "two": False, "other": False, "published": False, "html": True,
                             "anyCode": True, "empty": False}
    assert out["before"] == 0                                                           # nothing on its own
    assert out["put"]["path"] == "/api/artifacts/a1"
    assert out["put"]["body"] == {"files": [{"path": "index.md", "content": "# New plan"}], "base_version": 3,
                                  "label": "Applied from the chat"}
    assert out["label"] == "Applied"


@needs_node
def test_a_live_publish_moves_the_open_viewer_to_the_new_version():
    out = run_node("""
const { openArtifactViewer, showLatest } = await import("__JS__/components/artifact_viewer.js");
let current = JSON.parse(JSON.stringify(RECORD));
const client = fakeClient({ "/api/artifacts/a1": () => JSON.parse(JSON.stringify(current)) });
const viewer = await openArtifactViewer(client, "a1");
current.artifact.current_version = 4;
current.versions.push({ version: 4, created_at: "2026-11-15T10:00:00Z", author: "assistant", label: "" });
const gets = client.calls.filter((c) => c.path === "/api/artifacts/a1").length;
await showLatest(client, "a1", 4, { open: false }); await tick();
const toast = toasts.textContent;
const label = byClass(layer.lastElementChild, "artifact-version-label")[0]?.textContent;
const none = await showLatest(client, "zz", 1, { open: false });
console.log(JSON.stringify({ gets, after: client.calls.filter((c) => c.path === "/api/artifacts/a1").length, toast, label,
  version: viewer.state.artifact.current_version, none }));
""")
    assert out["after"] == out["gets"] + 1 and out["version"] == 4
    assert "Updated to v4" in out["toast"] and out["label"] == "v4 of 4" and out["none"] is None


@needs_node
def test_a_quick_action_puts_its_instruction_and_goes_with_the_message():
    out = run_node("""
const { mountArtifactChip, actionText, VIEWER_EVENT, SELECTION_EVENT } = await import("__JS__/components/artifact_chat_chip.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ user: { id: "u1" } });
const composer = { textarea: { value: "" }, setText(text) { this.textarea.value = text; }, updateButtons() {} };
const chip = mountArtifactChip(composer);
window.dispatchEvent(new CustomEvent(VIEWER_EVENT, { detail: { client: null, artifact: { id: "a1", title: "Plan", kind: "document", user_id: "u1" } } }));
window.dispatchEvent(new CustomEvent(SELECTION_EVENT, { detail: { artifact: { id: "a1" }, text: "Growth was  20%", action: "improve" } }));
await tick(); await tick();
const box = composer.textarea.value, first = chip.fields(), second = chip.fields();
composer.textarea.value = "";
window.dispatchEvent(new CustomEvent(SELECTION_EVENT, { detail: { artifact: { id: "a1" }, text: "x y", action: "bogus" } }));
await tick(); await tick();
console.log(JSON.stringify({ box, first, second, bogus: [composer.textarea.value, chip.fields()],
  explain: actionText("explain", "a b", "it"), it: actionText("translate", "a", "it"), en: actionText("translate", "a", "en"),
  ask: actionText("ask", "a"), empty: actionText("improve", "  ") }));
""")
    assert out["box"] == "Improve this passage: «Growth was 20%»"
    assert out["first"] == {"artifact_id": "a1", "artifact_selection": "Growth was  20%", "artifact_action": "improve"}
    assert out["second"] == {"artifact_id": "a1"}
    assert out["bogus"] == ["At this point: «x y» ", {"artifact_id": "a1", "artifact_selection": "x y"}]
    assert out["explain"] == "Explain this passage: «a b»"
    assert out["it"] == "Translate this passage into English: «a»" and out["en"] == "Translate this passage into Italian: «a»"
    assert out["ask"] == "" and out["empty"] == ""


@needs_node
def test_the_output_choice_goes_with_the_next_message_only():
    out = run_node("""
const { mountArtifactChip } = await import("__JS__/components/artifact_chat_chip.js");
const kinds = await import("__JS__/components/composer_artifact_kind.js");
const composer = { textarea: { value: "" }, setText(text) { this.textarea.value = text; }, updateButtons() {} };
const chip = mountArtifactChip(composer);
const none = chip.fields();
kinds.chooseArtifactKind("slides");
console.log(JSON.stringify({ none, first: chip.fields(), second: chip.fields() }));
""")
    assert out == {"none": {}, "first": {"artifact_kind": "slides"}, "second": {}}
