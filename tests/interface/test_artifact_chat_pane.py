"""
The chat inside an artifact (artifact_chat_pane.js, artifact_chat_thread.js, artifact_chat_suggestions.js), in node
with the fake DOM and engine client of test_artifacts_interface.py:
  - the kind's chips while the chat is empty; a chip without "…" sends at once, one with "…" fills the box;
  - the first message makes the artifact's own chat (POST .../chat), every message carries artifact_id; the streamed
    answer is drawn, a published version moves the view (onPublished) and shows "Version 4";
  - the saved history reopens with the artifact; Stop aborts and tells the engine;
  - the viewer of the user's own artifact holds the pane and its header switch (lit: class on); a viewer-only
    member gets no pane.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node

STREAM = """
function streaming(events, calls) {
  return async (payload, onEvent, signal) => { calls.push(payload);
    for (const event of events) { if (signal?.aborted) { const e = new Error("aborted"); e.name = "AbortError"; throw e; } onEvent(event); await tick(); } };
}
"""


@needs_node
def test_chips_first_message_stream_and_published_version():
    out = run_node(STREAM + """
const { mountChatPane, turnPayload, clampChatWidth } = await import("__JS__/components/artifact_chat_pane.js");
const s = await import("__JS__/components/artifact_chat_suggestions.js");
const sent = []; const published = [];
const client = fakeClient({ "/api/artifacts/a1/chat": (path, options) => (options.method === "POST"
  ? { artifact_id: "a1", chat_id: "c1", created: true } : { artifact_id: "a1", chat_id: null, created: false }) });
client.streamChat = streaming([{ type: "message_start" }, { type: "token", text: "Ecco " }, { type: "token", text: "fatto." },
  { type: "tool_call", call_id: "k1", name: "artifact_publish" },
  { type: "tool_result", call_id: "k1", name: "artifact_publish", ok: true, output: 'Updated the artifact "Deck" (slides, version 4) id a1 /a/a1/' },
  { type: "attachment", file: { kind: "artifact", id: "a1", version: 4 } }, { type: "message_end" }], sent);
const pane = mountChatPane({ client, artifact: { id: "a1", kind: "slides", title: "Deck", is_owner: true }, onPublished: (v) => published.push(v) });
await tick(); await tick();
const chips = byClass(pane.element, "artifact-chat-chip").map((n) => n.textContent);
await byClass(pane.element, "artifact-chat-chip").find((n) => n.textContent === "Change the theme to dark").click();
for (let i = 0; i < 12; i += 1) await tick();
const user = byClass(pane.element, "artifact-chat-bubble").map((n) => n.textContent);
const version = byClass(pane.element, "artifact-chat-version").map((n) => n.textContent);
const box = walk(pane.element).find((n) => n.tagName === "textarea");
await byClass(pane.element, "artifact-chat-chip").length;
console.log(JSON.stringify({ chips, user, version, published, payload: sent[0], posts: client.calls.filter((c) => c.method === "POST").map((c) => c.path),
  text: byClass(pane.element, "artifact-chat-text").map((n) => n.textContent).join(""), chipsAfter: byClass(pane.element, "artifact-chat-chip").length,
  box: box.value, more: s.needsMore("Add a slide about…"), fill: s.chipText("Add a slide about…"), page: s.suggestionsFor("nope").length,
  selected: turnPayload({ chatId: "c1", text: "x", attachmentIds: [], artifactId: "a1", selection: "Hello", action: "improve" }),
  widths: [clampChatWidth(100, 1400), clampChatWidth(5000, 1400), clampChatWidth(400, 600)] }));
""")
    assert out["chips"][:2] == ["Add a slide about…", "Change the theme to dark"] and len(out["chips"]) == 4
    assert out["posts"] == ["/api/artifacts/a1/chat"] and out["user"] == ["Change the theme to dark"]
    assert out["payload"]["conversation_id"] == "c1" and out["payload"]["artifact_id"] == "a1"
    assert out["payload"]["message"] == "Change the theme to dark" and "artifact_selection" not in out["payload"]
    assert out["published"] == [4] and out["version"] == ["Version 4"] and "Ecco fatto." in out["text"]
    assert out["chipsAfter"] == 0 and out["box"] == ""
    assert out["more"] is True and out["fill"] == "Add a slide about " and out["page"] == 3
    assert out["selected"]["artifact_selection"] == "Hello" and out["selected"]["artifact_action"] == "improve"
    assert out["widths"] == [260, 640, 300]


@needs_node
def test_history_reopens_and_stop_aborts():
    out = run_node(STREAM + """
const { mountChatPane } = await import("__JS__/components/artifact_chat_pane.js");
const client = fakeClient({ "/api/artifacts/a1/chat": { artifact_id: "a1", chat_id: "c9", created: false },
  "/api/chat/c9/stop": { stopped: true } });
client.conversation = async () => ({ id: "c9", messages: [
  { role: "user", content: "Aggiungi una slide", attachments: [] },
  { role: "tool", content: "secret tool output", attachments: [] },
  { role: "assistant", content: "", attachments: [], tool_calls: [{ name: "artifact_publish" }] },
  { role: "tool", content: 'Updated the artifact "Sheet" (spreadsheet, version 3) id a1 /a/a1/', attachments: [] },
  { role: "assistant", content: "Aggiunta.", attachments: [{ kind: "artifact", id: "a1", version: 2 }] }] });
let release;
client.stop = (id) => client.request(`/api/chat/${id}/stop`, { method: "POST" });
client.streamChat = (payload, onEvent, signal) => new Promise((resolve, reject) => {
  onEvent({ type: "token", text: "Lavoro..." });
  signal.addEventListener("abort", () => { const e = new Error("aborted"); e.name = "AbortError"; reject(e); }); release = resolve; });
const pane = mountChatPane({ client, artifact: { id: "a1", kind: "spreadsheet", title: "Sheet", is_owner: true }, onPublished() {} });
for (let i = 0; i < 6; i += 1) await tick();
const history = byClass(pane.element, "artifact-chat-message").map((n) => n.textContent);
const box = walk(pane.element).find((n) => n.tagName === "textarea");
box.value = "Aggiungi i totali"; await box.dispatch("input");
const send = byClass(pane.element, "artifact-chat-send")[0];
send.click(); for (let i = 0; i < 4; i += 1) await tick();
const stopLabel = send.attrs.title;
await send.click(); for (let i = 0; i < 6; i += 1) await tick();
console.log(JSON.stringify({ history, stopLabel, after: send.attrs.title, stops: client.calls.filter((c) => c.path === "/api/chat/c9/stop").length,
  chips: byClass(pane.element, "artifact-chat-chip").length }));
""")
    assert out["history"] == ["Aggiungi una slide", "Aggiunta.Version 3Version 2"]
    assert out["stopLabel"] == "Stop" and out["after"] == "Send" and out["stops"] == 1 and out["chips"] == 0


@needs_node
def test_the_viewer_holds_the_pane_for_who_may_change_it():
    out = run_node("""
const { openArtifactViewer } = await import("__JS__/components/artifact_viewer.js");
const own = JSON.parse(JSON.stringify(RECORD)); own.artifact.is_owner = true;
await openArtifactViewer(fakeClient({ "/api/artifacts/a1/chat": { artifact_id: "a1", chat_id: null }, "/api/artifacts/a1": own }), "a1");
const dialog = layer.lastElementChild;
const panes = byClass(dialog, "artifact-chat-pane").length;
const toggle = byClass(dialog, "artifact-chat-toggle")[0];
const before = { title: toggle.attrs.title, on: toggle.className.includes(" on") };
await toggle.click(); await tick();
const flipped = byClass(dialog, "artifact-chat-toggle")[0];
const after = { title: flipped.attrs.title, on: flipped.className.split(" ").includes("on") };
const member = JSON.parse(JSON.stringify(RECORD)); member.artifact.is_owner = false; member.artifact.role = "viewer";
await openArtifactViewer(fakeClient({ "/api/artifacts/a1": member }), "a1");
const viewerOnly = layer.lastElementChild;
console.log(JSON.stringify({ panes, before, after, memberPanes: byClass(viewerOnly, "artifact-chat-pane").length,
  memberToggle: byClass(viewerOnly, "artifact-chat-toggle").length, workspace: byClass(dialog, "artifact-workspace").length }));
""")
    assert out["panes"] == 1 and out["workspace"] == 1
    assert out["before"] == {"title": "Hide the chat", "on": True} and out["after"] == {"title": "Show the chat", "on": False}
    assert out["memberPanes"] == 0 and out["memberToggle"] == 0
