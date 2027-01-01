"""
The artifact panel beside the chat (interface/js/components/artifact_panel.js, artifact_viewer.js, artifact_header.js,
artifact_code_view.js, artifact_chat_actions.js), in node with the fake DOM of test_artifacts_interface.py plus the
panel's container:
  - an artifact opens in the panel (not a dialog), sandboxed; the remembered width, the resize keys, full screen,
    close; a second artifact takes the place of the first;
  - "< v2 of 3 >" steps through the versions (banner on an older one), Preview / Code (the source as stored, numbered
    and highlighted, never as markup), Copy;
  - the page's error bar and "Try fixing" (the error into the composer), Customize (a new chat, then the request);
  - the open chat's artifacts list (GET /api/artifacts?conversation_id=), its rows opening the panel.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node

PANEL = r"""
const panel = new FakeNode("aside"); panel.hidden = true; byId["artifact-panel"] = panel;
const stored = {};
globalThis.localStorage = { getItem: (key) => stored[key] ?? null, setItem: (key, value) => { stored[key] = String(value); } };
const appended = [];
document.addEventListener("carlegid:append-text", (event) => appended.push(event.detail.text));
const viewerEvents = [];
window.addEventListener("carlegid:artifact-viewer", (event) => viewerEvents.push(event.detail));
const SOURCE = { version: 3, entry: "index.html", source: "index.html", path: "index.html", truncated: false,
  content: '<!-- note -->\n<div class="x">Hi <b>there</b></div>\n<script>const n = 42; // done\n</script>' };
const recordClient = () => fakeClient({ "/api/artifacts/a1/source": () => SOURCE, "/api/artifacts/b2": { ...RECORD, artifact: { ...RECORD.artifact, id: "b2", title: "Other" } },
  "/api/artifacts/a1": () => JSON.parse(JSON.stringify(RECORD)) });
"""


@needs_node
def test_the_panel_opens_beside_the_chat_resizes_goes_full_screen_and_closes():
    out = run_node(PANEL + r"""
stored["carlegid.artifactPanelWidth"] = "520";
const { openArtifactViewer } = await import("__JS__/components/artifact_viewer.js");
const { clampWidth, MIN_WIDTH } = await import("__JS__/components/artifact_panel.js");
const client = recordClient();
const dialogsBefore = layer.children.length;
await openArtifactViewer(client, "a1");
const frame = walk(panel).find((n) => n.tagName === "iframe");
const opened = { hidden: panel.hidden, width: panel.style.width, dialogs: layer.children.length - dialogsBefore,
  sandbox: frame.attrs.sandbox, src: frame.attrs.src, title: byClass(panel, "artifact-title")[0].textContent,
  tools: walk(panel).filter((n) => n.className.includes("artifact-tool")).map((n) => n.attrs.title) };
await byClass(panel, "artifact-panel-resizer")[0].dispatch("keydown", { key: "ArrowLeft" });
const resized = stored["carlegid.artifactPanelWidth"];
await buttonsNamed(panel, "Full screen")[0].click();
const full = { on: panel.className.includes("fullscreen"), toggle: buttonsNamed(panel, "Leave full screen").length };
await buttonsNamed(panel, "Leave full screen")[0].click();
const left = panel.className.includes("fullscreen");
await openArtifactViewer(client, "b2");                          // takes the place of the first one
const second = byClass(panel, "artifact-title")[0].textContent;
const frames = walk(panel).filter((n) => n.tagName === "iframe").length;
await buttonsNamed(panel, "Close")[0].click();
console.log(JSON.stringify({ opened, resized, full, left, second, frames, closed: { hidden: panel.hidden, children: panel.children.length },
  clamps: [clampWidth(10, 1400), clampWidth(5000, 1400), clampWidth(600, 1400)], MIN_WIDTH,
  stops: viewerEvents.filter((d) => !d.frame).length }));
""")
    opened = out["opened"]
    assert opened["hidden"] is False and opened["width"] == "520px" and opened["dialogs"] == 0
    assert opened["sandbox"] == "allow-scripts" and opened["src"] == "http://engine/a/a1/#carlegid-downloads=off"   # opaque: no download starts
    assert opened["title"] == "Budget <b>2026</b>"                     # the title as text, never markup
    for tool in ("Previous version", "Next version", "Copy", "Download", "Share", "More actions", "Full screen", "Close"):
        assert tool in opened["tools"], tool
    assert out["resized"] == "552"                                     # ArrowLeft widens by one step, kept
    assert out["full"] == {"on": True, "toggle": 1} and out["left"] is False
    assert out["second"] == "Other" and out["frames"] == 1
    assert out["closed"] == {"hidden": True, "children": 0} and out["stops"] >= 2   # each close stops the bridge
    assert out["clamps"] == [out["MIN_WIDTH"], 1080, 600]


@needs_node
def test_version_arrows_code_view_and_copy():
    out = run_node(PANEL + r"""
const { openArtifactViewer } = await import("__JS__/components/artifact_viewer.js");
const { tokenize, languageOf, codeLines } = await import("__JS__/components/artifact_code_view.js");
const client = recordClient();
await openArtifactViewer(client, "a1");
const label = () => byClass(panel, "artifact-version-label")[0].textContent;
const frame = () => walk(panel).find((n) => n.tagName === "iframe");
const start = { label: label(), nextDisabled: buttonsNamed(panel, "Next version")[0].disabled };
await buttonsNamed(panel, "Previous version")[0].click();
const back = { label: label(), src: frame().attrs.src, banner: byClass(panel, "artifact-version-banner")[0].hidden };
await buttonsNamed(panel, "Previous version")[0].click();
const oldest = { label: label(), src: frame().attrs.src, prevDisabled: buttonsNamed(panel, "Previous version")[0].disabled };
await buttonsNamed(panel, "Next version")[0].click(); await buttonsNamed(panel, "Next version")[0].click();
const current = { label: label(), src: frame().attrs.src, banner: byClass(panel, "artifact-version-banner")[0].hidden };
await buttonsNamed(panel, "Code")[0].click(); await tick();
const code = byClass(panel, "artifact-code")[0];
const view = { frameHidden: frame().hidden, lines: byClass(code, "artifact-code-line").length,
  numbers: byClass(code, "artifact-code-number").map((n) => n.textContent),
  classes: [...new Set(walk(code).map((n) => n.className).filter((c) => c.startsWith("tok-")))].sort(),
  markup: walk(code).filter((n) => n._html !== undefined).length, language: code.attrs["data-language"],
  checked: buttonsNamed(panel, "Code")[0].attrs["aria-checked"] };
await buttonsNamed(panel, "Copy")[0].click(); await tick();
await buttonsNamed(panel, "Preview")[0].click();
console.log(JSON.stringify({ start, back, oldest, current, view, copied, toast: toasts.textContent, previewFrame: frame().hidden,
  sourceCalls: client.calls.filter((c) => c.path.includes("/source")).map((c) => c.path),
  tokens: tokenize("const a = 'x'; // c", "script").map((t) => t.cls), py: tokenize("def f(): return 1  # n", "python").map((t) => t.cls),
  langs: ["a.HTML", "b.tsx", "c.css", "d.py", "e.md", "f.mmd", ""].map(languageOf),
  multiline: codeLines("/* a\nb */ x", "script").map((line) => line.map((t) => t.cls)) }));
""")
    assert out["start"] == {"label": "v3 of 3", "nextDisabled": True}
    assert out["back"]["label"] == "v2 of 3" and out["back"]["src"] == "http://engine/a/a1/v/2/#carlegid-downloads=off" and out["back"]["banner"] is False
    assert out["oldest"] == {"label": "v1 of 3", "src": "http://engine/a/a1/v/1/#carlegid-downloads=off", "prevDisabled": True}
    assert out["current"] == {"label": "v3 of 3", "src": "http://engine/a/a1/#carlegid-downloads=off", "banner": True}
    view = out["view"]
    assert view["frameHidden"] is True and view["lines"] == 4 and view["numbers"] == ["1", "2", "3", "4"]
    assert {"tok-comment", "tok-tag", "tok-attr", "tok-string"} <= set(view["classes"]) and view["markup"] == 0
    assert view["language"] == "markup" and view["checked"] == "true"
    assert out["copied"] == [out["copied"][0]] and "<b>there</b>" in out["copied"][0] and "Copied" in out["toast"]
    assert out["sourceCalls"] == ["/api/artifacts/a1/source"]          # read once, for the Code view and Copy
    assert out["previewFrame"] is False
    assert out["tokens"] == ["keyword", "", "string", "", "comment"]
    assert out["py"] == ["keyword", "", "keyword", "", "number", "", "comment"]
    assert out["langs"] == ["markup", "script", "css", "python", "markdown", "plain", "plain"]
    assert out["multiline"] == [["comment"], ["comment", ""]]


@needs_node
def test_the_pages_error_bar_try_fixing_and_customize():
    out = run_node(PANEL + r"""
const { openArtifactViewer } = await import("__JS__/components/artifact_viewer.js");
const { appState } = await import("__JS__/state/app_state.js");
const newChat = new FakeNode("button"); byId["new-chat"] = newChat;
newChat.addEventListener("click", () => appState.set({ currentConversationId: null }));   // what the chat controller does
const client = recordClient();
await openArtifactViewer(client, "a1");
for (let i = 0; i < 20 && !viewerEvents.some((d) => d.onPageError); i += 1) await tick();   // the bridge module loads
const bar = () => byClass(panel, "artifact-error-bar")[0];
const before = bar().hidden;
viewerEvents.find((d) => d.onPageError).onPageError({ message: "ReferenceError: chart is not defined", where: "index.html:12:5" });
const shown = { hidden: bar().hidden, text: bar().textContent };
await buttonsNamed(panel, "Try fixing")[0].click();
await buttonsNamed(panel, "Dismiss")[0].click();
const dismissed = bar().hidden;
await buttonsNamed(panel, "More actions")[0].click();
await buttonsNamed(lastMenu(), "Customize")[0].click(); await tick();
console.log(JSON.stringify({ before, shown, dismissed, appended }));
""")
    assert out["before"] is True and out["shown"]["hidden"] is False
    assert "This AppliCE has an error" in out["shown"]["text"] and "chart is not defined" in out["shown"]["text"]
    assert out["dismissed"] is True
    fix, change = out["appended"]
    assert "ReferenceError: chart is not defined" in fix and "(id a1)" in fix and "index.html:12:5" in fix
    assert "Budget <b>2026</b>" in change and "(id a1)" in change and "artifact_read" in change


@needs_node
def test_the_chats_artifacts_list_and_the_live_card_opening_the_panel():
    out = run_node(PANEL + r"""
const { appState } = await import("__JS__/state/app_state.js");
const { startChatArtifacts } = await import("__JS__/components/artifact_chat_actions.js");
const { showArtifactCard } = await import("__JS__/components/artifact_card.js");
const chip = new FakeNode("button"); chip.hidden = true; byId["chat-artifacts"] = chip;
const client = fakeClient({ "/api/artifacts?conversation_id=c1": { artifacts: [
  { id: "a1", title: "Budget", kind: "dashboard", conversation_id: "c1", updated_at: new Date().toISOString() },
  { id: "x9", title: "Stray", kind: "page", conversation_id: "other" }] }, "/api/artifacts?": { artifacts: [] },
  "/api/artifacts/a1": () => JSON.parse(JSON.stringify(RECORD)) });
const opened = [];
appState.set({ currentConversationId: null });
const list = startChatArtifacts(client, { open: (artifact) => opened.push(artifact.id) });
await list.refresh();
const empty = chip.hidden;
appState.set({ currentConversationId: "c1" });
await list.refresh();
const count = byClass(chip, "artifact-chat-count")[0].textContent;
await chip.click();
const rows = byClass(lastMenu(), "artifact-menu-item");
const rowText = rows.map((r) => r.textContent);
await rows[0].click();
// A live artifact_publish card opens the panel at once; the history redraw only shows the card
const turn = { toolSteps: new Map([["c1", { name: "artifact_publish" }]]), attachments: new FakeNode("div"), context: { client } };
showArtifactCard(turn, { call_id: "c1", ok: true, output: JSON.stringify({ artifact_id: "a1", version: 3 }) });
await tick(); await tick();
const afterHistory = panel.hidden;
showArtifactCard(turn, { call_id: "c1", ok: true, output: JSON.stringify({ artifact_id: "a1", version: 3 }) }, { live: true });
for (let i = 0; i < 20 && panel.hidden; i += 1) await tick();
console.log(JSON.stringify({ empty, visible: !chip.hidden, count, rowText, opened, afterHistory, afterLive: panel.hidden,
  calls: client.calls.map((c) => c.path).filter((p) => p.startsWith("/api/artifacts?")) }));
""")
    assert out["empty"] is True and out["visible"] is True and out["count"] == "1"
    assert len(out["rowText"]) == 1 and "Budget" in out["rowText"][0] and "Dashboard" in out["rowText"][0]
    assert out["opened"] == ["a1"]
    assert set(out["calls"]) == {"/api/artifacts?conversation_id=c1"}  # no chat: no request
    assert out["afterHistory"] is True and out["afterLive"] is False
