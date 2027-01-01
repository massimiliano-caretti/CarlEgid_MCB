"""
The artifacts page (docs/ARTIFACTS.md §7; interface/js/components/artifacts_page.js, artifact_tiles.js,
artifact_examples.js), in node with the fake DOM and engine client of test_artifacts_interface.py:
  - the home: tabs All / Yours / Shared with you, the four icon buttons, the one-time tip, the create tiles (a kind the
    engine does not store yet is dim; a click makes a blank: the engine's, else the minimal source), the empty states;
  - the cards: pinned first, a live miniature per card (never the session token), at most MAX_LIVE_PREVIEWS at once,
    made only when seen; the "…" menu pins, connects and deletes (after the confirmation), a shared item's menu only
    opens or removes it from the list; the list view with the owner; the filter popover and the search reach the list
    request; leaving (a chat picked) restores the chat;
  - Inspiration: the examples with their live miniatures, search, "Use as a base" (POST /api/artifacts with the
    example's sources) and "Customize in chat".
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node

PAGE_SETUP = r"""
const pageRoot = new FakeNode("section"); pageRoot.className = "artifacts-page"; byId["artifacts-page"] = pageRoot;
const newChat = new FakeNode("button"); let newChats = 0; newChat.addEventListener("click", () => { newChats += 1; }); byId["new-chat"] = newChat;
const composed = []; document.addEventListener("carlegid:append-text", (event) => composed.push(event.detail.text));
const EXAMPLES = { examples: [
  { name: "focus_timer", kind: "react", title: "Focus timer", description: "A pomodoro timer.", frame_url: "/a/_example/focus_timer/",
    files: [{ path: "App.jsx", content: "export default function App() { return null; }" }] },
  { name: "sign_in_flow", kind: "mermaid", title: "Sign-in flow", description: "A flowchart.", frame_url: "/a/_example/sign_in_flow/",
    files: [{ path: "diagram.mmd", content: "flowchart TD\n A --> B" }] }] };
const rows = (n) => Array.from({ length: n }, (_, i) => ({ id: `r${i}`, title: `Row ${i}`, kind: "page", updated_at: `2026-11-${String(10 + (i % 5)).padStart(2, "0")}T10:00:00Z`,
  pinned: i === 3, frame_url: `/a/r${i}/@key${i}/` }));
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const frames = () => walk(pageRoot).filter((n) => n.tagName === "iframe");
const tabNamed = (label) => walk(pageRoot).find((n) => n.attrs.role === "tab" && n.textContent === label);
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_the_home_tabs_create_tiles_tip_and_empty_states():
    out = run_page("""
const { openArtifactsPage, newArtifactRequest, SCOPES } = await import("__JS__/components/artifacts_page.js");
const { appState } = await import("__JS__/state/app_state.js");
const created = { id: "new1", title: "Untitled document", kind: "document", current_version: 1, versions: [] };
let refusedOnce = false;
const client = fakeClient({ "/api/artifacts/examples": EXAMPLES, "/api/artifacts/kinds": { kinds: ["page", "document", "slides", "dashboard", "design"] },
  "/api/artifacts": (path, options) => {
    if (options.method === "POST") {
      if (!(options.body.files || []).length && !refusedOnce) { refusedOnce = true; throw Object.assign(new Error("needs its entry file"), { status: 400 }); }
      return created;
    }
    return { artifacts: [] };
  } });
let closed = 0;
const page = openArtifactsPage(client, { onClose: () => { closed += 1; } });
await tick(); await tick();
const tabs = walk(pageRoot).filter((n) => n.attrs.role === "tab").map((n) => [n.textContent, n.attrs["aria-selected"]]);
const tools = byClass(pageRoot, "artifacts-icon-button").map((n) => n.attrs["aria-label"]);
const tiles = byClass(pageRoot, "artifacts-create-tile").map((n) => [n.attrs["data-kind"], n.textContent, n.className.includes("unavailable")]);
const tipText = byClass(pageRoot, "artifacts-tip")[0].textContent;
const emptyText = byClass(pageRoot, "artifacts-empty")[0]?.textContent;
// a tile: a blank document, the engine's blank first, then the minimal source
await byClass(pageRoot, "artifacts-create-tile")[0].click(); await tick(); await tick();
const posts = client.calls.filter((c) => c.method === "POST").map((c) => c.body);
// the shared tab: its own empty state
await tabNamed("Shared with you").click(); await tick();
const sharedEmpty = byClass(pageRoot, "artifacts-empty")[0]?.textContent;
const tilesOnShared = !byClass(pageRoot, "artifacts-create")[0].hidden;
// the tip goes away for good
await byClass(pageRoot, "artifacts-tip-close")[0].click();
const tipGone = byClass(pageRoot, "artifacts-tip")[0].hidden;
appState.set({ currentConversationId: null }); await tick(); await tick();
console.log(JSON.stringify({ tab: page.state.tab, scopes: SCOPES, tabs, tools, tiles, tipText, emptyText, posts, sharedEmpty, tilesOnShared,
  tipGone, closed, request: newArtifactRequest(), after: { open: document.body.classList.contains("artifacts-page-open"), hidden: pageRoot.hidden },
  calls: client.calls.map((c) => c.path) }));
""")
    assert out["tab"] == "shared" and out["scopes"] == {"all": "everything", "mine": "mine", "shared": "with_me"}
    assert out["tabs"] == [["All", "true"], ["Yours", "false"], ["Shared with you", "false"]]
    assert out["tools"] == ["Search", "Filter", "List view", "New"]
    assert [kind for kind, _, _ in out["tiles"]] == ["document", "slides", "spreadsheet", "design", "dashboard", "notebook", "whiteboard",
                                                           "voice", "conceptmap", "timeline", "form", "board", "projectmap",
                                                           "audiosummary", "explainer", "quiz", "infographic", "tracker", "page", "react",
                                                           "mermaid", "code", "svg"]
    assert [label for _, label, _ in out["tiles"]][:2] == ["Documents", "Presentations"]
    assert {kind: off for kind, _, off in out["tiles"]} == {"document": False, "slides": False, "spreadsheet": True,
                                                            "design": False, "dashboard": False, "whiteboard": True,
                                                            "voice": True, "conceptmap": True, "timeline": True, "form": True,
                                                            "board": True, "quiz": True, "infographic": True, "tracker": True,
                                                            "page": False, "react": True, "mermaid": True, "code": True,
                                                            "svg": True, "projectmap": True, "audiosummary": True,
                                                            "explainer": True, "notebook": True}   # not in this engine's kinds: dim
    assert "work on them together with CarlEgid" in out["tipText"] and "The Showcase is empty" in out["emptyText"]
    assert out["posts"][0] == {"kind": "document", "title": "Untitled document", "files": [], "language": "en"}
    assert out["posts"][1]["files"] == [{"path": "index.md", "content": "# Untitled document\n\n"}]
    assert "Nothing shared with you yet" in out["sharedEmpty"] and out["tilesOnShared"] is True
    assert out["tipGone"] is True and out["closed"] == 1 and out["after"] == {"open": False, "hidden": True}
    assert "/api/artifacts?scope=everything" in out["calls"] and "/api/artifacts?scope=with_me" in out["calls"]
    assert "/api/artifacts/kinds" in out["calls"]


@needs_node
def test_cards_rows_menus_filters_search_and_shared_items():
    out = run_page("""
const { openArtifactsPage, closeArtifactsPage } = await import("__JS__/components/artifacts_page.js");
const { MAX_LIVE_PREVIEWS } = await import("__JS__/components/artifact_tiles.js");
const shared = { id: "s1", title: "Team notes", kind: "document", updated_at: "2026-11-14T10:00:00Z", pinned: false, is_owner: false,
  shared_with_me: true, owner_name: "Ada", frame_url: "/a/s1/@tok123tok123tok123/", share_url: "/a/s1/@tok123tok123tok123/" };
const client = fakeClient({ "/api/artifacts/examples": EXAMPLES, "/api/artifacts/kinds": { kinds: [] }, "/api/artifacts/r3/pin": {},
  "/api/artifacts/r0": { deleted: true }, "/api/artifacts": () => ({ artifacts: [...rows(15), shared] }) });
const page = openArtifactsPage(client);
await tick(); await tick();
const tiles = byClass(pageRoot, "artifact-tile");
const live = frames();
const order = tiles.map((n) => n.attrs["data-artifact-id"]).slice(0, 2);
const sharedMeta = byClass(tiles.find((n) => n.attrs["data-artifact-id"] === "s1"), "artifact-tile-meta")[0].textContent;
await byClass(tiles[0], "artifact-tile-more")[0].click(); await tick();
const menuLabels = walk(lastMenu()).filter((n) => n.tagName === "button").map((n) => n.attrs.title);
await buttonsNamed(lastMenu(), "Unpin")[0].click(); await tick();
const s1 = byClass(pageRoot, "artifact-tile").find((n) => n.attrs["data-artifact-id"] === "s1");
await byClass(s1, "artifact-tile-more")[0].click(); await tick();
const sharedMenu = walk(lastMenu()).filter((n) => n.tagName === "button").map((n) => n.attrs.title);
const r0 = byClass(pageRoot, "artifact-tile").find((n) => n.attrs["data-artifact-id"] === "r0");
await byClass(r0, "artifact-tile-more")[0].click(); await tick();
buttonsNamed(lastMenu(), "Delete")[0].click(); await tick();
await buttonsNamed(layer.lastElementChild, "Delete").at(-1).click(); await tick();
// the list view, then the filter popover and the search field
await byClass(pageRoot, "view-toggle")[0].click(); await tick();
const rowsShown = byClass(pageRoot, "artifact-row").filter((n) => !n.className.includes("artifact-rows-header")).length;
const sharedRow = byClass(pageRoot, "artifact-row").find((n) => n.attrs["data-artifact-id"] === "s1");
const owner = byClass(sharedRow, "artifact-row-owner")[0].textContent;
await byClass(pageRoot, "filter-toggle")[0].click(); await tick();
const popover = byClass(document.body, "artifacts-popover")[0];
const slides = walk(popover).find((n) => n.tagName === "input" && n.value === "slides");
await slides.dispatch("change"); await tick();
const filterOn = byClass(pageRoot, "filter-toggle")[0].className.includes("on");
await byClass(pageRoot, "search-toggle")[0].click();
const search = byClass(pageRoot, "artifacts-search-input")[0];
search.value = "plan"; await search.dispatch("input"); await wait(300); await tick();
closeArtifactsPage();
console.log(JSON.stringify({ count: tiles.length, live: live.length, max: MAX_LIVE_PREVIEWS, order, sharedMeta, menuLabels, sharedMenu,
  rowsShown, owner, filterOn, view: page.state.view, srcs: live.map((f) => f.attrs.src),
  calls: client.calls.map((c) => [c.method, c.path]), framesAfterClose: frames().length }));
""")
    assert out["count"] == 16 and out["live"] == out["max"] == 12
    assert all("SESSION-SECRET" not in src for src in out["srcs"])
    assert out["order"][0] == "r3" and out["sharedMeta"].startswith("Shared by Ada")
    assert out["menuLabels"] == ["Open", "Unpin", "Connect a connector", "Open in a new tab", "Save a copy", "Move to a folder",
                                  "Delete"]
    assert out["sharedMenu"] == ["Open", "Open in a new tab", "Save a copy", "Remove from my list"]
    assert ["POST", "/api/artifacts/r3/unpin"] in out["calls"] and ["DELETE", "/api/artifacts/r0"] in out["calls"]
    assert out["rowsShown"] == 16 and out["owner"] == "Shared by Ada" and out["view"] == "list"
    assert out["filterOn"] is True
    paths = [path for _, path in out["calls"]]
    assert "/api/artifacts?scope=everything&kind=slides" in paths and "/api/artifacts?scope=everything&kind=slides&q=plan" in paths
    assert out["framesAfterClose"] == 0


@needs_node
def test_previews_start_only_when_seen_and_stay_within_the_limit():
    out = run_node("""
const { PreviewPool } = await import("__JS__/components/artifact_tiles.js");
let observer = null;
globalThis.IntersectionObserver = class { constructor(callback) { this.callback = callback; this.watched = []; observer = this; }
  observe(node) { this.watched.push(node); } disconnect() { this.watched = []; } };
const pool = new PreviewPool(2);
const [a, b, c] = ["a", "b", "c"].map(() => new FakeNode("span"));
pool.watch(a, "/a/1/"); pool.watch(b, "/a/2/"); pool.watch(c, "/a/3/");
const before = pool.live.size;
const see = (node, on) => observer.callback([{ target: node, isIntersecting: on }]);
see(a, true); see(b, true); see(c, true);
const allVisible = [...pool.live.keys()].map((n) => [a, b, c].indexOf(n));
see(a, false);                                   // a scrolls away: its frame goes to c, still waiting on screen
const swapped = [...pool.live.keys()].map((n) => [a, b, c].indexOf(n));
const aFrames = a.children.filter((n) => n.tagName === "iframe").length;
await c.children.find((n) => n.tagName === "iframe").dispatch("load");
const loaded = c.classList.contains("loaded");
pool.reset();
console.log(JSON.stringify({ before, watched: 3, allVisible, swapped, aFrames, loaded,
  afterReset: pool.live.size + c.children.filter((n) => n.tagName === "iframe").length }));
""")
    assert out["before"] == 0                        # nothing loads before it is seen
    assert out["allVisible"] == [0, 1]               # all on screen: the third keeps its icon
    assert out["swapped"] == [1, 2] and out["aFrames"] == 0
    assert out["loaded"] is True and out["afterReset"] == 0


@needs_node
def test_an_example_opens_large_and_is_used_as_a_base_or_customized_in_chat():
    out = run_page("""
const { openExample, filterExamples, copyBody, exampleRequest } = await import("__JS__/components/artifact_examples.js");
const created = { id: "new1", title: "Focus timer", kind: "react", current_version: 1, versions: [] };
const client = fakeClient({ "/api/artifacts": (path, options) => (options.method === "POST" ? created : { artifacts: [] }) });
let copiedRecord = null;
const example = EXAMPLES.examples[0];
const { dialog } = openExample(client, example, { onCopied: (record) => { copiedRecord = record; } });
const frame = walk(dialog).find((n) => n.tagName === "iframe");
await buttonsNamed(dialog, "Use as a base")[0].click(); await tick();
const post = client.calls.find((c) => c.method === "POST");
const second = openExample(client, EXAMPLES.examples[1]).dialog;
await buttonsNamed(second, "Customize in chat")[0].click(); await tick();
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ currentConversationId: null }); await tick(); await tick();
console.log(JSON.stringify({ frame: [frame.attrs.src, frame.attrs.sandbox], post, copied: copiedRecord?.id, newChats, composed,
  request: exampleRequest(example), body: copyBody(example),
  filtered: [filterExamples(EXAMPLES.examples, { q: "flow" }).length, filterExamples(EXAMPLES.examples, { kind: "react" }).length,
    filterExamples(EXAMPLES.examples, { q: "diagram" }).length, filterExamples(EXAMPLES.examples, {}).length] }));
""")
    assert out["frame"] == ["http://engine/a/_example/focus_timer/", "allow-scripts allow-downloads"]   # our own page
    assert out["post"]["path"] == "/api/artifacts" and out["post"]["body"] == out["body"]
    assert out["body"]["kind"] == "react" and out["body"]["files"][0]["path"] == "App.jsx"
    assert out["copied"] == "new1"
    assert out["newChats"] == 1 and out["composed"][-1].startswith('Make me a diagram like the example "Sign-in flow"')
    assert out["request"].startswith('Make me an AppliCE like the example "Focus timer" (A pomodoro timer.)')
    assert out["filtered"] == [1, 1, 1, 2]           # "diagram": the kind's label is searched too


@needs_node
def test_a_jupyter_notebook_is_imported_as_a_codicebook():
    out = run_page("""
const { importedSource, importFile, IMPORT_ACCEPT, MAX_NOTEBOOK_IMPORT_BYTES } = await import("__JS__/components/artifact_create.js");
const source = importedSource("Growth curve.ipynb", '{"cells": []}');
const client = fakeClient({ "/api/artifacts": () => ({ id: "n1", kind: "notebook" }) });
const big = { name: "huge.ipynb", size: MAX_NOTEBOOK_IMPORT_BYTES + 1, text: async () => "" };
let tooLarge = ""; try { await importFile(client, big); } catch (error) { tooLarge = error.message; }
const fine = { name: "a.ipynb", size: 5 * 1024 * 1024, text: async () => '{"cells": []}' };
const made = await importFile(client, fine);
console.log(JSON.stringify({ source, accepts: IMPORT_ACCEPT.split(",").includes(".ipynb"), tooLarge, made,
  posted: client.calls.filter((c) => c.method === "POST").map((c) => c.body) }));
""")
    assert out["source"] == {"kind": "notebook", "title": "Growth curve",
                             "files": [{"path": "notebook.ipynb", "content": '{"cells": []}'}]}
    assert out["accepts"] is True and out["tooLarge"] == "The file is too large to import here (at most 12 MB)"
    assert out["made"]["id"] == "n1" and out["posted"][0]["kind"] == "notebook"      # 5 MB: above the 4 MB of the rest
    assert out["posted"][0]["description"] == "Imported from a.ipynb"
