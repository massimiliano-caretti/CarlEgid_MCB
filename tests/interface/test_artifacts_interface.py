"""
Artifacts interface ("Artefatti", docs/ARTIFACTS.md §7; interface/js/components/artifact*.js), in node with a small
fake DOM and a fake engine client that answers with the shapes of §3 and records every request:
  - the API helpers: query strings, envelopes, diff answers, served paths, the frame address never carries the token;
  - the chat card of artifact_publish ({artifact_id, url, version}) and its place in the tool-result rendering;
  - the viewer (here in its dialog host; the panel beside the chat: test_artifact_panel.py): sandbox="allow-scripts"
    only, versions (view, compare, restore), pin and delete from the "..." menu, delete after confirmation;
  - the share dialog (visibility, rotate), the #/artifacts addresses; the static wiring (sidebar entry, stylesheets,
    the page's container, "/artifacts", main.js / engine_client.js untouched). The page itself: test_artifacts_page.py.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

FAKE_DOM = r"""
const matches = (node, simple) => simple.split(".").every((part, i) => (i === 0 ? !part || node.tagName === part
  : node.className.split(" ").includes(part)));
class FakeNode {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.className = "";
    this._text = ""; this.parentNode = null; this.hidden = false; this.dataset = {}; this.value = ""; this.style = {}; }
  append(...nodes) { for (const node of nodes) { node.remove?.(); node.parentNode = this; this.children.push(node); } }
  prepend(...nodes) { for (const node of nodes.reverse()) { node.parentNode = this; this.children.unshift(node); } }
  insertBefore(node, ref) { const i = this.children.indexOf(ref); node.parentNode = this;
    if (i < 0) this.children.push(node); else this.children.splice(i, 0, node); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((n) => n !== this); this.parentNode = null; }
  replaceWith(node) { const p = this.parentNode; if (!p) return; const i = p.children.indexOf(this);
    p.children[i] = node; node.parentNode = p; this.parentNode = null; }
  replaceChildren(...nodes) { this.children.forEach((n) => { n.parentNode = null; }); this.children = []; this.append(...nodes); }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return this.attrs[name] ?? null; }
  addEventListener(name, handler) { (this.listeners[name] ||= []).push(handler); }
  removeEventListener() {}
  dispatch(name, event = {}) { return Promise.all((this.listeners[name] || []).map((h) => h({ preventDefault() {}, stopPropagation() {}, target: this, ...event }))); }
  click() { return this.dispatch("click"); }
  focus() {}
  getClientRects() { return [1]; }
  closest() { return null; }
  get classList() { const self = this; return { add(c) { if (!this.contains(c)) self.className = `${self.className} ${c}`.trim(); },
    remove(c) { self.className = self.className.split(" ").filter((name) => name && name !== c).join(" "); }, toggle() {},
    contains: (c) => self.className.split(" ").includes(c) }; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((n) => n.textContent).join(""); }
  set innerHTML(value) { this._html = String(value); this.firstElementChild = new FakeNode("svg"); }
  querySelectorAll(selector) {
    return selector.split(",").map((s) => s.trim().split(/\s+/)).flatMap((chain) => walk(this).slice(1).filter((n) => {
      if (!matches(n, chain[chain.length - 1])) return false;
      let p = n.parentNode; for (let i = chain.length - 2; i >= 0; i -= 1) { while (p && !matches(p, chain[i])) p = p.parentNode; if (!p) return false; p = p.parentNode; }
      return true; }));
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
function walk(node, out = []) { out.push(node); node.children.forEach((child) => walk(child, out)); return out; }
const byClass = (root, name) => walk(root).filter((n) => n.className.split(" ").includes(name));
const buttonsNamed = (root, text) => walk(root).filter((n) => n.tagName === "button" && (n.textContent === text || n.attrs.title === text));
globalThis.Node = FakeNode;
const layer = new FakeNode("div"); const toasts = new FakeNode("div");
const docListeners = {};
globalThis.window = { marked: { setOptions() {} }, DOMPurify: () => ({ addHook() {}, sanitize: (h) => h }), opened: [],
  open(...args) { this.opened.push(args); }, matchMedia: () => ({ matches: false }),
  // window and document share one listener map here (the viewer tells the runtime bridge on window)
  addEventListener: (name, h) => (docListeners[name] ||= []).push(h), removeEventListener() {},
  dispatchEvent: (event) => { (docListeners[event.type] || []).forEach((h) => h(event)); return true; } };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.history = { replaceState() {} };
globalThis.location = { hash: "", pathname: "/", search: "", origin: "http://ui" };
const byId = {};                                   // what getElementById finds besides the layers (a test adds the panel)
globalThis.document = { createElement: (tag) => new FakeNode(tag), createTextNode: (text) => { const n = new FakeNode("#text");
  n._text = String(text); return n; }, getElementById: (id) => (id === "dialog-layer" ? layer : id === "toast-layer" ? toasts : byId[id] || null),
  documentElement: {}, body: new FakeNode("body"), activeElement: null,
  addEventListener: (name, h) => (docListeners[name] ||= []).push(h), removeEventListener() {},
  dispatchEvent: (event) => { (docListeners[event.type] || []).forEach((h) => h(event)); return true; } };
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const copied = [];
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: { writeText: async (text) => { copied.push(text); } } } });
// The last popup menu (Download, "...") the header opened
const lastMenu = () => [...document.body.children].reverse().find((n) => n.className.includes("artifact-menu"));
const menuItem = async (dialog, label) => { await buttonsNamed(dialog, "More actions")[0].click(); return buttonsNamed(lastMenu(), label)[0]; };
// A fake engine client: the answers of docs/ARTIFACTS.md §3, every request recorded
function fakeClient(answers = {}) {
  const calls = [];
  return { calls, token: "SESSION-SECRET", url: (p) => `http://engine${p}`, authHeaders: () => ({ Authorization: "Bearer SESSION-SECRET" }),
    withToken: (u) => `${u}?token=SESSION-SECRET`,
    async request(path, options = {}) { calls.push({ path, method: options.method || "GET", body: options.body ?? null });
      for (const [prefix, answer] of Object.entries(answers)) if (path.startsWith(prefix)) return typeof answer === "function" ? answer(path, options) : answer;
      return {}; } };
}
const RECORD = { artifact: { id: "a1", title: "Budget <b>2026</b>", description: "Family budget", icon: "chart", kind: "dashboard",
  visibility: "private", current_version: 3, created_at: "2026-11-10T10:00:00Z", updated_at: "2026-11-15T09:00:00Z", pinned: false, url: "/a/a1/" },
  versions: [{ version: 1, created_at: "2026-11-10T10:00:00Z", author: "assistant", label: "first" },
             { version: 3, created_at: "2026-11-15T09:00:00Z", author: "user", label: "" },
             { version: 2, created_at: "2026-11-12T10:00:00Z", author: "page", label: "edit" }] };
"""


def run_node(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", (FAKE_DOM + script).replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_api_helpers_read_the_answers_of_section_3_and_never_put_the_token_in_the_frame():
    out = run_node("""
const api = await import("__JS__/components/artifacts_api.js");
const client = fakeClient();
const { artifact, versions } = api.readRecord(RECORD);
console.log(JSON.stringify({
  query: api.listQuery({ scope: "mine", kind: "slides", q: " plan & co ", pinned: true }), empty: api.listQuery({}),
  list: api.readList({ artifacts: [{ id: "x" }, null, { title: "no id" }] }).length, bare: api.readList([{ id: "y" }]).length,
  order: versions.map((v) => v.version), title: artifact.title, flat: api.readRecord(RECORD.artifact).artifact.id,
  diffs: [await api.readDiff("+a"), await api.readDiff({ diff: "-b" }), await api.readDiff({ lines: [{ op: "add", text: "c" }, " d"] }),
          await api.readDiff({ text: async () => "@@ e" })],
  paths: [api.pagePath("a1"), api.pagePath("a1", 2), api.pagePath("a1", 2, "img/my photo.png")],
  frames: [api.frameUrl(client, artifact), api.frameUrl(client, artifact, 3), api.frameUrl(client, artifact, 1),
           api.frameUrl(client, { id: "z", frame_url: "/a/z/?view=short" }), api.frameUrl(client, { id: "q", url: "javascript:alert(1)" })],
  kinds: [api.kindOf({ kind: "slides" }), api.kindOf({ kind: "evil" }), api.kindOf(null)],
  mine: [api.isMine({ user_id: 1 }, 1), api.isMine({ user_id: 1 }, 2), api.isMine({ is_owner: false }, 1), api.isMine({}, null)],
}));
""")
    assert out["query"] == "?scope=mine&kind=slides&q=plan%20%26%20co&pinned=true" and out["empty"] == ""
    assert out["list"] == 1 and out["bare"] == 1
    assert out["order"] == [3, 2, 1] and out["flat"] == "a1"
    assert out["diffs"] == ["+a", "-b", "+c\n d", "@@ e"]
    assert out["paths"] == ["/a/a1/", "/a/a1/v/2/", "/a/a1/v/2/img/my%20photo.png"]
    assert out["frames"][:4] == ["http://engine/a/a1/", "http://engine/a/a1/", "http://engine/a/a1/v/1/", "http://engine/a/z/?view=short"]
    assert out["frames"][4] == "http://engine/a/q/"                     # a non-http url from the record is never framed
    assert not any("SESSION-SECRET" in frame for frame in out["frames"])
    assert out["kinds"] == ["slides", "page", "page"]
    assert out["mine"] == [True, False, False, True]


@needs_node
def test_chat_card_of_artifact_publish_and_its_place_in_the_tool_results():
    out = run_node("""
const { artifactFromToolResult, renderArtifactCard } = await import("__JS__/components/artifact_card.js");
const { AssistantTurnView } = await import("__JS__/components/turn_views.js");
const { showArtifactCard } = await import("__JS__/components/artifact_card.js");
const parsed = [
  artifactFromToolResult("artifact_publish", JSON.stringify({ artifact_id: "a1", url: "/a/a1/", version: 1 })),
  artifactFromToolResult("artifact_publish", 'Published: {"artifact_id": "a1", "url": "/a/a1/", "version": 4, "title": "Plan"}'),
  artifactFromToolResult("write_file", JSON.stringify({ artifact_id: "a1" })),
  artifactFromToolResult("artifact_publish", JSON.stringify({ artifact_id: "../etc", version: 1 })),
  artifactFromToolResult("artifact_publish", "ERROR: too large"),
];
const card = renderArtifactCard({ ...parsed[1], title: '<img src=x onerror=alert(1)>' }, { client: fakeClient() });
const readOnly = renderArtifactCard(parsed[0], {});
const turn = new AssistantTurnView({ client: fakeClient(), avatarUrl: "" });
turn.addToolCall({ call_id: "c1", name: "artifact_publish", arguments: "{}" });
const ok = { call_id: "c1", ok: true, output: JSON.stringify({ artifact_id: "a9", url: "/a/a9/", version: 2 }) };
turn.setToolResult(ok); showArtifactCard(turn, ok);              // what chat_events.js and chat_view.js do
turn.addToolCall({ call_id: "c2", name: "artifact_publish", arguments: "{}" });
const failed = { call_id: "c2", ok: false, output: JSON.stringify({ artifact_id: "a8", version: 1 }) };
turn.setToolResult(failed); showArtifactCard(turn, failed);
const cards = byClass(turn.attachments, "artifact-card");
console.log(JSON.stringify({ parsed, text: card.textContent, html: walk(card).filter((n) => n._html !== undefined && n.tagName !== "span").length,
  buttons: buttonsNamed(card, "Open the AppliCE").length, readOnlyButtons: walk(readOnly).filter((n) => n.tagName === "button").length,
  created: readOnly.textContent, turnCards: cards.map((c) => c.attrs["data-artifact-id"]) }));
""")
    first, second, other, unsafe, failed = out["parsed"]
    assert first == {"id": "a1", "url": "/a/a1/", "version": 1, "title": "", "kind": "page"}
    assert second["version"] == 4 and second["title"] == "Plan"
    assert other is None and unsafe is None and failed is None
    assert "<img src=x onerror=alert(1)>" in out["text"] and "version 4" in out["text"]   # model text only as text
    assert out["buttons"] == 1 and out["readOnlyButtons"] == 0
    assert "AppliCE created" in out["created"]
    assert out["turnCards"] == ["a9"]                                    # a failed publish gets no card


@needs_node
def test_the_card_attachment_draws_the_artifact_card_once_and_no_download_chip():
    out = run_node("""
const { AssistantTurnView } = await import("__JS__/components/turn_views.js");
const { showArtifactAttachment, artifactFromAttachment } = await import("__JS__/components/artifact_card.js");
const turn = new AssistantTurnView({ client: fakeClient(), avatarUrl: "" });
const file = { kind: "artifact", id: "a5", title: "Spesa", artifact_kind: "spreadsheet", version: 1, url: "/a/a5/" };
turn.addAttachment(file); showArtifactAttachment(turn, file);   // what chat_events.js and chat_view.js do
turn.addAttachment(file); showArtifactAttachment(turn, file);   // the history redraw after the live one: still one
console.log(JSON.stringify({ cards: byClass(turn.attachments, "artifact-card").length,
  chips: byClass(turn.attachments, "attachment-file").length, parsed: artifactFromAttachment(file),
  bad: artifactFromAttachment({ kind: "artifact", id: "../x" }), other: artifactFromAttachment({ kind: "image", id: "a" }) }));
""")
    assert out["cards"] == 1 and out["chips"] == 0
    assert out["parsed"] == {"id": "a5", "url": "/a/a5/", "title": "Spesa", "version": 1, "kind": "spreadsheet"}
    assert out["bad"] is None and out["other"] is None


@needs_node
def test_viewer_frames_the_page_sandboxed_and_its_toolbar_calls_the_api():
    out = run_node("""
const { openArtifactViewer, FRAME_SANDBOX, diffRows } = await import("__JS__/components/artifact_viewer.js");
const client = fakeClient({ "/api/artifacts/a1/versions/": { diff: "--- v2\\n+++ v3\\n@@ -1 +1 @@\\n-old\\n+new" },
  "/api/artifacts/a1/restore": { id: "a1", current_version: 4 }, "/api/artifacts/a1/pin": {}, "/api/artifacts/a1/files": { files: [] },
  "/api/artifacts/a1": () => JSON.parse(JSON.stringify(RECORD)) });
const changes = [];
document.addEventListener("carlegid:artifacts-changed", (e) => changes.push(e.detail.id));
const viewers = [];
document.addEventListener("carlegid:artifact-viewer", (e) => viewers.push(Boolean(e.detail.frame && e.detail.slot)));
const viewer = await openArtifactViewer(client, "a1");
const dialog = layer.lastElementChild;
const frame = () => walk(dialog).find((n) => n.tagName === "iframe");
const first = { sandbox: frame().attrs.sandbox, src: frame().attrs.src, referrer: frame().attrs.referrerpolicy };
const tools = walk(dialog).filter((n) => n.className.includes("artifact-tool")).map((n) => n.attrs.title);
const more = (await buttonsNamed(dialog, "More actions")[0].click(), walk(lastMenu()).filter((n) => n.tagName === "button").map((n) => n.attrs.title));
await (await menuItem(dialog, "Pin")).click();
await (await menuItem(dialog, "Version history")).click();
const versionRows = byClass(dialog, "artifact-versions")[0].children.length;
await buttonsNamed(dialog, "View").at(-1).click();            // version 1
const old = { src: frame().attrs.src, sandbox: frame().attrs.sandbox, banner: byClass(dialog, "artifact-version-banner")[0].textContent };
const [older, newer] = walk(dialog).filter((n) => n.tagName === "select");
const preselected = [older, newer].map((select) => select.children.find((o) => o.attrs.selected !== undefined)?.value);
older.value = preselected[0]; newer.value = preselected[1];      // the fake select has no value of its own
await buttonsNamed(dialog, "Compare")[0].click(); await tick();
const diff = byClass(dialog, "artifact-diff")[0].children.map((n) => n.className);
await buttonsNamed(dialog, "Restore this version")[0].click(); await tick();
(await menuItem(dialog, "Delete")).click(); await tick();          // waits for the confirmation
const confirm = layer.lastElementChild;
const confirmText = confirm.textContent;
await buttonsNamed(confirm, "Delete").at(-1).click(); await tick();
console.log(JSON.stringify({ preselected, first, tools, more, versionRows, old, diff, confirmText, calls: client.calls, changes, viewers,
  rows: diffRows("+a\\n-b\\n@@ c\\n d").map((r) => r.cls), sandboxConst: FRAME_SANDBOX, open: layer.children.includes(dialog) }));
""")
    assert out["sandboxConst"] == "allow-scripts"
    assert out["first"] == {"sandbox": "allow-scripts", "src": "http://engine/a/a1/#carlegid-downloads=off", "referrer": "no-referrer"}
    assert "allow-same-origin" not in out["old"]["sandbox"] and out["old"]["src"] == "http://engine/a/a1/v/1/#carlegid-downloads=off"
    assert "version 1" in out["old"]["banner"] and "3" in out["old"]["banner"]
    for tool in ("Previous version", "Next version", "Copy", "Download", "Share", "More actions", "Close"):
        assert tool in out["tools"], tool
    assert "Full screen" not in out["tools"]                         # only the panel beside the chat goes full screen
    for item in ("Customize", "Pin", "Open in a new tab", "Version history", "Delete"):
        assert item in out["more"], item
    assert "Comments" not in out["more"]                             # ART-C registers it (setCommentsPanel)
    assert out["versionRows"] == 3 and out["preselected"] == ["2", "3"]   # compare starts at the previous -> the current
    assert out["diff"] == ["diff-meta", "diff-meta", "diff-hunk", "diff-del", "diff-add"]
    calls = [(c["method"], c["path"], c["body"]) for c in out["calls"]]
    assert ("POST", "/api/artifacts/a1/pin", None) in calls
    assert ("GET", "/api/artifacts/a1/versions/3/diff?against=2", None) in calls
    assert ("POST", "/api/artifacts/a1/restore", {"version": 1}) in calls
    assert "permanently deleted" in out["confirmText"]
    assert calls[-1] == ("DELETE", "/api/artifacts/a1", None)          # only after the confirmation
    assert out["changes"] and set(out["changes"]) == {"a1"}
    assert out["viewers"][0] is True and True in out["viewers"][1:] and out["open"] is False   # viewing v1 framed again
    assert out["rows"] == ["add", "del", "hunk", "context"]


@needs_node
def test_viewer_of_someone_elses_artifact_has_no_share_restore_or_delete():
    out = run_node("""
const { openArtifactViewer, setCommentsPanel } = await import("__JS__/components/artifact_viewer.js");
const drawn = [];
setCommentsPanel(({ slot, artifact }) => { drawn.push(artifact.id); slot.append(document.createElement("p")); });
const record = JSON.parse(JSON.stringify(RECORD)); record.artifact.is_owner = false; record.artifact.visibility = "shared";
const client = fakeClient({ "/api/artifacts/a1": record });
await openArtifactViewer(client, "a1");
const dialog = layer.lastElementChild;
const tools = walk(dialog).filter((n) => n.className.includes("artifact-tool")).map((n) => n.attrs.title);
await buttonsNamed(dialog, "More actions")[0].click();
const more = walk(lastMenu()).filter((n) => n.tagName === "button").map((n) => n.attrs.title);
await buttonsNamed(lastMenu(), "Comments")[0].click();
await (await menuItem(dialog, "Version history")).click();
const missing = await (await import("__JS__/components/artifact_viewer.js")).openArtifactViewer(fakeClient({ "/api/artifacts/zz":
  () => { const e = new Error("Not Found"); e.status = 404; throw e; } }), "zz");
console.log(JSON.stringify({ tools, more, drawn, restore: buttonsNamed(dialog, "Restore").length,
  missing: layer.lastElementChild.textContent }));
""")
    assert "Share" not in out["tools"] and "Delete" not in out["more"] and "Pin" in out["more"]
    assert "Comments" in out["more"] and out["drawn"] == ["a1"]
    assert out["restore"] == 0
    assert "does not exist or is not shared with you" in out["missing"]


@needs_node
def test_share_dialog_sets_the_visibility_copies_and_rotates_the_link():
    out = run_node("""
const { openArtifactShareDialog, readShare, absoluteLink } = await import("__JS__/components/artifact_share.js");
let n = 0;
const client = fakeClient({ "/api/artifacts/a1/share": (path, options) => ({ visibility: options.body.visibility,
  share_url: options.body.visibility === "shared" ? `/a/a1/?share=t${n += 1}` : "" }) });
const artifact = { id: "a1", title: "Budget", visibility: "private" };
openArtifactShareDialog(client, artifact);
const dialog = layer.lastElementChild;
const shared = walk(dialog).find((n) => n.tagName === "input" && n.value === "shared");
await shared.dispatch("change"); await tick();
const link = walk(dialog).find((n) => n.tagName === "input" && n.attrs.readonly !== undefined);
const firstLink = link?.value;
buttonsNamed(dialog, "Rotate the link")[0].click(); await tick();   // waits for the confirmation
const confirm = layer.lastElementChild;
await buttonsNamed(confirm, "Rotate the link").at(-1).click(); await tick();
console.log(JSON.stringify({ calls: client.calls.filter((c) => c.path.endsWith("/share")).map((c) => c.body), firstLink, artifact,
  read: readShare({ url: "/x" }, "shared"), abs: [absoluteLink(client, "/a/x/"), absoluteLink(client, "https://h/a"), absoluteLink(client, "")],
  copy: buttonsNamed(dialog, "Copy the link").length }));
""")
    assert out["calls"] == [{"visibility": "shared"}, {"visibility": "shared", "rotate": True}]
    assert out["firstLink"] == "http://engine/a/a1/?share=t1"
    assert out["artifact"]["visibility"] == "shared" and out["artifact"]["share_url"] == "/a/a1/?share=t2"
    assert out["read"] == {"visibility": "shared", "link": "/x"}
    assert out["abs"] == ["http://engine/a/x/", "https://h/a", ""]
    assert out["copy"] == 1


@needs_node
def test_artifacts_addresses_and_pinned_rows():
    out = run_node("""
const { artifactsRoute, pinnedRows } = await import("__JS__/components/artifacts_sidebar.js");
const opened = [];
const rows = pinnedRows([{ id: "a", title: "One", kind: "slides" }, { id: "b" }], (a) => opened.push(a.id));
await rows[1].click();
console.log(JSON.stringify({ routes: ["#/artifacts", "#/artifacts/", "#/artifacts/a_1-B", "#/artifacts/../x", "#/c/abc", ""].map(artifactsRoute),
  rows: rows.map((r) => r.textContent), opened }));
""")
    assert out["routes"] == [{"gallery": True}, {"gallery": True}, {"id": "a_1-B"}, None, None, None]
    assert out["rows"] == ["One", "Untitled AppliCE"] and out["opened"] == ["b"]


def test_static_wiring_and_the_size_limits():
    index = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert 'id="open-artifacts"' in index and 'id="artifact-pins"' in index and "css/artifacts.css" in index
    assert "css/artifacts_page.css" in index and '<section class="artifacts-page" id="artifacts-page" hidden' in index
    assert '<aside class="artifact-panel" id="artifact-panel" hidden' in index and 'id="chat-artifacts"' in index
    sidebar = (JS / "components" / "sidebar.js").read_text(encoding="utf-8")
    assert 'import("./artifacts_sidebar.js")' in sidebar
    slash = (JS / "components" / "slash_commands.js").read_text(encoding="utf-8")
    assert 'id: "artifacts"' in slash and '"carlegid:open-artifacts"' in slash
    assert 'import("./artifacts_page.js")' in (JS / "components" / "artifacts_sidebar.js").read_text(encoding="utf-8")
    for name in ("main.js", "api/engine_client.js"):                  # at their limit: the section loads on demand
        text = (JS / name).read_text(encoding="utf-8")
        assert len(text.splitlines()) <= 600 and "artifact" not in text.lower(), name
    own = sorted((JS / "components").glob("artifact*.js")) + [ROOT / "interface" / "css" / name
                                                             for name in ("artifacts.css", "artifacts_page.css")]
    assert len(own) == 55                         # the home, collaboration (share people / embed, changes, collab menu),
    #                                               the speech calls, Settings > AppliCE, the panel's keys, the writing state,
    #                                               the chat inside the artifact (pane, thread, suggestions), "always allow",
    #                                               the page's Save on a newer version (conflict), the one-click Fix,
    #                                               live artifacts (preview, push, notices, select an element, visual diff),
    #                                               "Keep in the Showcase" under a long answer, the keyboard care, the Run panel,
    #                                               the interface's theme in the frame, the panel kept for a reload,
    #                                               the noun of each kind (AppliCE, Document, Diagram...), a CodiCEBook's kernel calls,
    #                                               "Install this AppliCE as an app" (RG-11), a CodiCEBook's browser kernel (NB-7),
    #                                               a form's responses calls (AP-2), a code snippet's Run in its page,
    #                                               a page's export (AP-3)
    for path in own:
        assert len(path.read_text(encoding="utf-8").splitlines()) <= 600, path.name
    viewer = (JS / "components" / "artifact_viewer.js").read_text(encoding="utf-8")
    assert 'FRAME_SANDBOX = "allow-scripts"' in viewer and "withToken" not in viewer
    css = (ROOT / "interface" / "css" / "artifacts.css").read_text(encoding="utf-8")
    assert "@media (max-width: 767px)" in css and ".artifact-panel.fullscreen" in css
    assert (ROOT / "interface" / "assets" / "icons" / "lucide" / "LICENSE").read_text(encoding="utf-8").startswith("ISC License")


def test_the_strings_are_in_every_catalog():
    from tests.support.script_folders import add_script_folders
    add_script_folders("i18n")
    import extract_i18n

    catalogs = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in (ROOT / "interface" / "i18n").glob("??.json")}
    assert set(catalogs) == set(extract_i18n.LANGUAGES)  # one start-up catalog per interface language but English
    assert catalogs["it"]["Open the AppliCE"] == "Apri l'AppliCE" and catalogs["it"]["Showcase"] == "Vetrina"
    for code, catalog in catalogs.items():
        for key in ("Open the AppliCE", "Showcase", "Rotate the link", "Delete the AppliCE?", "Version {version}"):
            assert catalog.get(key), (code, key)
    for path in (ROOT / "interface" / "i18n").glob("*.json"):
        assert path.read_text(encoding="utf-8").endswith("\n"), path.name


@needs_node
def test_a_frame_without_allow_downloads_is_told_so_and_never_widened():
    out = run_node("""
const { markDownloads, OWN_ORIGIN_SANDBOX } = await import("__JS__/components/artifacts_api.js");
const { EXAMPLE_SANDBOX } = await import("__JS__/components/artifact_examples.js");
const { FRAME_SANDBOX } = await import("__JS__/components/artifact_viewer.js");
console.log(JSON.stringify({
  opaque: markDownloads("http://engine/a/a1/#carlegid-theme=dark", FRAME_SANDBOX),
  again: markDownloads("http://engine/a/a1/#carlegid-downloads=off", "allow-scripts"),
  own: markDownloads("http://art/a/a1/@k/#carlegid-theme=light&carlegid-downloads=off", OWN_ORIGIN_SANDBOX),
  example: markDownloads("http://engine/a/_example/x/", EXAMPLE_SANDBOX), none: markDownloads("", "allow-scripts"),
  sandboxes: [FRAME_SANDBOX, EXAMPLE_SANDBOX] }));
""")
    assert out["opaque"] == "http://engine/a/a1/#carlegid-theme=dark&carlegid-downloads=off"
    assert out["again"] == "http://engine/a/a1/#carlegid-downloads=off"
    assert out["own"] == "http://art/a/a1/@k/#carlegid-theme=light"
    assert out["example"] == "http://engine/a/_example/x/" and out["none"] == ""
    assert out["sandboxes"] == ["allow-scripts", "allow-scripts allow-downloads"]
