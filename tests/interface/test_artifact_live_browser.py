"""
Live artifacts in headless Chromium, on the real modules served statically (skipped without a browser;
docs/ARTIFACTS.md §7 "Live preview", "Live versions", "Compare versions", "Select an element"):
  - the shared morph routine keeps the nodes that stay (focus, what was typed), moves an element by its id, and the
    interface's copy is the engine's byte for byte;
  - the live preview builds a page up in place from partial HTML, shows React as growing source, and the panel takes
    the "artifact_draft" events (a gap stops it);
  - the page bridge morphs a served page on the viewer's command (nonce checked, typing waits unless forced) and its
    select mode picks an element without running the page's own handler;
  - the viewer's live part follows the version stream, morphs or shows the "New version" chip; the picker's card
    sends a request about one element; the visual comparison draws both layouts and walks the changes;
  - a version pushed while the user types in the page (live check 2026-12-13): the header keeps naming the version
    the page SHOWS ("v3 of 4"), the "New version 4" chip and the live region speak of the newer one and no "Updated
    to v4" is said; after Update the header, the live region and the change note move together.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from engine.assistant.artifacts.runtime import bridge
from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parents[2]


def _evaluate(directory: Path, script: str, path: str = "/js/state/app_state.js"):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(directory)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}{path}", wait_until="domcontentloaded")
            out = page.evaluate(script)
            browser.close()
    finally:
        server.shutdown()
    return out


def test_the_morph_copies_are_the_same_file():
    canonical = ROOT / "interface" / "js" / "utils" / "dom_morph.js"
    copy = ROOT / "engine" / "assistant" / "artifacts" / "runtime" / "dom_morph.js"
    assert canonical.read_bytes() == copy.read_bytes()


MORPH = r"""
async () => {
  await import("/js/utils/dom_morph.js");
  const Morph = globalThis.CarlEgidMorph;
  document.body.innerHTML = '<main id="m"><h1>Old</h1><input id="q"><p id="a">A</p><p id="b">B</p><script>1</script></main>';
  const main = document.getElementById("m");
  const h1 = main.querySelector("h1"), input = document.getElementById("q"), b = document.getElementById("b");
  input.value = "typed";
  input.focus();
  const wanted = new DOMParser().parseFromString('<main id="m" class="x"><h1>New</h1><input id="q" placeholder="P"><p id="b">B2</p><p>C</p><p id="a">A</p></main>', "text/html").body.firstChild;
  const added = [];
  const counts = Morph.morphNode(main, wanted, { keep: (n) => n.tagName === "SCRIPT", onAdd: (n) => added.push(n.tagName) });
  return {
    same: [main.querySelector("h1") === h1, document.getElementById("q") === input, document.getElementById("b") === b],
    text: [...main.children].map((n) => n.tagName + ":" + n.textContent),
    typed: input.value, focus: document.activeElement === input, placeholder: input.placeholder,
    cls: main.className, added, counts,
  };
}
"""


def test_the_morph_keeps_what_stays():
    out = _evaluate(INTERFACE, MORPH)
    assert out["same"] == [True, True, True]
    assert out["text"] == ["H1:New", "INPUT:", "P:B2", "P:C", "P:A", "SCRIPT:1"]      # moved by id, the script kept
    assert out["typed"] == "typed" and out["focus"] is True and out["placeholder"] == "P"
    assert out["cls"] == "x" and out["added"] == ["P"] and out["counts"]["added"] == 1


PREVIEW = r"""
async () => {
  const live = await import("/js/components/artifact_live.js");
  const out = {};
  out.modes = [live.previewMode("react", ""), live.previewMode(null, "a.svg"), live.previewMode(null, "", "<!doctype html><p>"),
    live.previewMode("document", ""), live.previewMode("mermaid", ""), live.previewMode(null, "x.py")];
  out.closable = [live.closableHtml("<p>Hi <b"), live.closableHtml("<p>a &amp"), live.closableHtml("<p>x<!-- no")];
  const preview = live.createLivePreview({ kind: "page" });
  document.body.append(preview.element);
  const frame = preview.element.querySelector("iframe");
  await new Promise((r) => frame.addEventListener("load", r, { once: true }));
  const settle = () => new Promise((r) => setTimeout(r, 600));
  preview.push("<style>h1{color:red}</style><h1>Hel");
  await settle();
  const doc = frame.contentDocument;
  const h1 = doc.querySelector("h1");
  out.first = h1?.textContent;
  preview.push("<style>h1{color:red}</style><h1>Hello</h1><p onclick=\"x()\">World<script>parent.hacked=1</script><a href=\"javascript:x()\">l</a>");
  await settle();
  out.second = [doc.querySelector("h1") === h1, doc.querySelector("h1").textContent, doc.querySelector("p")?.textContent,
    doc.querySelector("p").hasAttribute("onclick"), doc.querySelectorAll("script").length, doc.querySelector("a").hasAttribute("href"),
    Boolean(window.hacked), getComputedStyle(doc.querySelector("h1")).color];
  out.sandbox = frame.getAttribute("sandbox");
  preview.finish();
  out.building = preview.element.classList.contains("building");
  const react = live.createLivePreview({ kind: "react" });
  document.body.append(react.element);
  react.push("export default function App() {\n  return <h1>Hi</h1>;\n}\nconst x");
  await settle();
  out.react = [react.mode, react.element.querySelectorAll(".artifact-live-chunk .artifact-code-line").length,
    react.element.querySelector(".artifact-live-tail").textContent.includes("const x"),
    react.element.querySelector(".artifact-live-note").hidden];
  // the panel: artifact_draft events, a gap stops the preview
  const { observeArtifactWriting } = await import("/js/components/artifact_writing.js");
  (await import("/js/state/app_state.js")).appState.set({ config: { artifact_live_preview: true } });
  const holder = document.createElement("aside");
  holder.id = "artifact-panel";
  holder.hidden = true;
  document.body.append(holder);
  observeArtifactWriting({ type: "artifact_writing", kind: "page" });
  observeArtifactWriting({ type: "artifact_draft", text: "<h2>Draft", at: 0, kind: "page", path: "index.html" });
  await new Promise((r) => setTimeout(r, 300));
  const panelFrame = holder.querySelector(".artifact-live iframe");
  if (panelFrame && !panelFrame.contentDocument?.body) await new Promise((r) => panelFrame.addEventListener("load", r, { once: true }));
  observeArtifactWriting({ type: "artifact_draft", text: " grows</h2>", at: 9 });
  await settle();
  out.panel = [Boolean(panelFrame), holder.querySelector(".artifact-writing-text").hidden, panelFrame?.contentDocument?.querySelector("h2")?.textContent];
  observeArtifactWriting({ type: "artifact_draft", text: "<p>lost</p>", at: 999 });
  observeArtifactWriting({ type: "artifact_draft", text: "<p>after</p>", at: 20 });
  await settle();
  out.gap = panelFrame?.contentDocument?.querySelector("p") === null;
  observeArtifactWriting({ type: "done" });
  out.closed = holder.querySelector(".artifact-live") === null;
  return out;
}
"""


def test_the_live_preview_builds_the_page_up():
    out = _evaluate(INTERFACE, PREVIEW)
    assert out["modes"] == ["source", "svg", "html", "markdown", "mermaid", "source"]
    assert out["closable"] == ["<p>Hi ", "<p>a ", "<p>x"]
    assert out["first"] == "Hel"
    same, heading, paragraph, handler, scripts, link, hacked, color = out["second"]
    assert same is True and heading == "Hello" and paragraph.startswith("World")
    assert handler is False and scripts == 0 and link is False and hacked is False
    assert color == "rgb(255, 0, 0)"                                    # the page's own style applies
    assert out["sandbox"] == "allow-same-origin" and out["building"] is False
    assert out["react"] == ["source", 3, True, False]
    assert out["panel"] == [True, True, "Draft grows"]
    assert out["gap"] is True and out["closed"] is True


PAGE = """<!doctype html><html><head><title>T</title><style>p{margin:0}</style></head><body>
<h1 id="title">Old title</h1><div class="card"><button onclick="window.ran = (window.ran || 0) + 1">Go</button>
<input id="name"></div><div style="height:3000px"></div><p>end</p></body></html>"""
NEW_PAGE = """<!doctype html><html><head><title>T2</title><style>p{margin:0}</style></head><body>
<h1 id="title">New title</h1><div class="card"><button onclick="window.ran = (window.ran || 0) + 1">Go</button>
<input id="name"><span>added</span></div><div style="height:3000px"></div><p>end</p></body></html>"""

BRIDGE = r"""
async (pages) => {
  const NONCE = "abcdefghijklmnop0123";
  const frame = document.createElement("iframe");
  frame.style.cssText = "width:600px;height:400px";
  document.body.append(frame);
  const notices = [];
  window.addEventListener("message", (event) => { if (event.source === frame.contentWindow && event.data?.method) notices.push(event.data); });
  frame.src = "page.html#carlegid-bridge=" + NONCE;
  await new Promise((r) => frame.addEventListener("load", r, { once: true }));
  const win = frame.contentWindow, doc = frame.contentDocument;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const send = (data, nonce = NONCE) => win.postMessage({ carlegid: 1, nonce, ...data }, "*");
  const out = {};
  const title = doc.getElementById("title");
  win.scrollTo(0, 500);
  send({ event: "morph", html: pages.next, scope: "", version: 2 }, "wrong-nonce-wrong-nonce");
  await wait(200);
  out.ignored = [notices.length, doc.getElementById("title").textContent];
  const input = doc.getElementById("name");
  input.focus();
  input.value = "typing";
  win.scrollTo(0, 500);                                      // the focus scrolled the field into view
  send({ event: "morph", html: pages.next, scope: "", version: 2 });
  await wait(200);
  out.editing = notices.map((n) => [n.method, n.params.ok, n.params.reason, n.nonce === NONCE]);
  send({ event: "morph", html: pages.next, scope: "", version: 2, force: true });
  await wait(200);
  out.forced = notices.slice(-1).map((n) => [n.method, n.params.version, n.params.ok]);
  out.page = [doc.getElementById("title") === title, title.textContent, doc.querySelector(".card span")?.textContent,
    doc.getElementById("name").value, doc.activeElement === doc.getElementById("name"), win.scrollY, doc.title,
    doc.querySelectorAll("script[data-carlegid-bridge]").length];
  input.blur();
  const attach = win.Element.prototype.attachShadow;      // the outline's closed shadow root, seen by the test only
  win.Element.prototype.attachShadow = function (options) { const root = attach.call(this, options); win.pickRoot = root; return root; };
  send({ event: "pick", on: true });
  await wait(100);
  const frameWait = () => new Promise((r) => win.requestAnimationFrame(() => win.requestAnimationFrame(r)));
  doc.getElementById("title").dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
  doc.querySelector(".card button").dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
  await frameWait();
  await wait(250);                                          // the outline's short transition
  const outlined = win.pickRoot.firstChild.getBoundingClientRect(), button = doc.querySelector(".card button").getBoundingClientRect();
  out.lastHovered = Math.abs(outlined.top + 2 - button.top) < 1 && Math.abs(outlined.width - 4 - button.width) < 1;
  doc.querySelector(".card button").dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
  doc.querySelector(".card button").click();
  await frameWait();
  await wait(150);
  out.outlineLeft = [win.pickRoot.firstChild.style.display, win.pickRoot.lastChild.style.display];
  const pick = notices.filter((n) => n.method === "pick").slice(-1)[0];
  out.pick = pick ? [pick.params.selector, pick.params.tag, pick.params.text, pick.params.html.startsWith("<button")] : null;
  out.ran = win.ran || 0;
  out.found = pick ? doc.querySelectorAll(pick.params.selector).length : 0;
  send({ event: "pick", on: true });
  await wait(50);
  doc.getElementById("title").click();
  await wait(100);
  out.byId = notices.filter((n) => n.method === "pick").slice(-1)[0]?.params.selector;
  send({ event: "pick", on: true });
  await wait(50);
  doc.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await wait(100);
  out.cancel = notices.filter((n) => n.method === "pick").slice(-1)[0]?.params.cancel === true;
  doc.querySelector(".card button").click();
  out.after = win.ran || 0;                                  // select mode off: the page's own click runs again
  return out;
}
"""


def test_the_page_bridge_morphs_and_picks(tmp_path):
    (tmp_path / "page.html").write_text(bridge.inject(PAGE, "page"), encoding="utf-8")
    (tmp_path / "index.html").write_text("<!doctype html><title>viewer</title>", encoding="utf-8")
    out = _evaluate_with(tmp_path, BRIDGE, {"next": NEW_PAGE})
    assert out["ignored"] == [0, "Old title"]                 # a command without the page's nonce does nothing
    assert out["editing"] == [["morphed", False, "editing", True]]
    assert out["forced"] == [["morphed", 2, True]]
    same, title, added, typed, focused, scrolled, doc_title, bridges = out["page"]
    assert same is True and title == "New title" and added == "added"
    assert typed == "typing" and focused is True and scrolled == 500 and doc_title == "T2" and bridges == 1
    assert out["pick"] == ["body > div:nth-of-type(1) > button:nth-of-type(1)", "button", "Go", True]
    assert out["ran"] == 0 and out["found"] == 1
    assert out["lastHovered"] is True                         # the outline follows the last element hovered
    assert out["outlineLeft"] == ["none", "none"]             # no outline left on the page after the pick
    assert out["byId"] == "#title"
    assert out["cancel"] is True and out["after"] == 1


EARLY_ERROR = r"""
async () => {
  const frame = document.createElement("iframe");
  document.body.append(frame);
  const notices = [];
  window.addEventListener("message", (event) => { if (event.source === frame.contentWindow && event.data?.method) notices.push(event.data); });
  frame.src = "throws.html";                                 // the viewer adds the nonce only after the frame started
  await new Promise((r) => frame.addEventListener("load", r, { once: true }));
  await new Promise((r) => setTimeout(r, 100));
  const before = notices.length;
  frame.src = "throws.html#carlegid-bridge=abcdefghijklmnop0123";
  await new Promise((r) => setTimeout(r, 300));
  return { before, after: notices.map((n) => [n.method, n.nonce, n.params.message.includes("missingFunction")]) };
}
"""


def test_an_error_thrown_before_the_nonce_reaches_the_viewer(tmp_path):
    """Live 2026-12-13 on the artifacts origin: the page loads before the viewer puts the nonce in its address, so an
    error thrown at load was dropped and the error bar (and Fix) never showed."""
    page = "<!doctype html><p>x</p><script>missingFunction()</script>"
    (tmp_path / "throws.html").write_text(bridge.inject(page, "page"), encoding="utf-8")
    (tmp_path / "index.html").write_text("<!doctype html><title>viewer</title>", encoding="utf-8")
    out = _evaluate_with(tmp_path, EARLY_ERROR, None)
    assert out["before"] == 0
    assert out["after"] == [["error", "abcdefghijklmnop0123", True]]


def _evaluate_with(directory: Path, script: str, argument):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(directory)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/index.html", wait_until="domcontentloaded")
            out = page.evaluate(script, argument)
            browser.close()
    finally:
        server.shutdown()
    return out


VIEWER = r"""
async () => {
  const { appState } = await import("/js/state/app_state.js");
  appState.set({ config: { artifact_live_push: true } });
  const push = await import("/js/components/artifact_push.js");
  const out = {};
  // the stream: hello, a version, a keepalive, then gone (no reconnection after it)
  const body = (text) => new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(text)); c.close(); } });
  const seen = [];
  let calls = 0;
  const client = { url: (p) => p, authHeaders: () => ({}) };
  await push.followVersions(client, "a1", { signal: new AbortController().signal, wait: async () => {},
    onVersion: (v, e) => seen.push([e, v]), onGone: (d) => seen.push(["gone", d.deleted]),
    fetchImpl: async (url) => { calls += 1; return calls === 1 ? { ok: false, status: 500 }
      : { ok: true, status: 200, body: body('event: hello\ndata: {"version": 1}\n\n: keepalive\n\nevent: version\ndata: {"version": 2, "author": "assistant"}\n\nevent: gone\ndata: {"deleted": true}\n\n') }; } });
  out.stream = [calls, seen];
  out.off = await push.followVersions(client, "a1", { signal: new AbortController().signal, onVersion: () => {}, fetchImpl: async () => ({ status: 404 }) });
  // the viewer's part: morph on a version, the chip while typing, the picker
  appState.set({ config: { artifact_live_push: false } });           // no stream in this part
  const stage = document.createElement("div");
  document.body.append(stage);
  const state = { artifact: { id: "a1", kind: "page", current_version: 1, role: "owner", owner: true }, shown: null, mode: "preview" };
  const commands = [];
  let answer = { ok: true, reason: "" };
  const asked = [];
  let live;
  const pages = [];
  const fakeClient = { url: (p) => p, authHeaders: () => ({}),
    request: async (path) => { pages.push(path); return { morph: true, html: "<p>new</p>", scope: "" }; } };
  live = push.createLive({ client: fakeClient, id: "a1", stage, state, chat: () => ({ ask: async (text, target) => { asked.push([text, target.selector]); return true; } }),
    latest: () => {}, reloadFrame: () => commands.push(["reload"]), render: () => {}, frame: () => null });
  live.detail.onBridge((event, data) => {
    commands.push([event, data.version ?? data.on, data.force || false]);
    if (event === "morph") setTimeout(() => live.detail.onLiveNotice("morphed", { version: data.version, ...answer }), 10);
    return true;
  });
  out.offApply = await live.apply(2, 1);                              // the setting off: the viewer reloads
  appState.set({ config: { artifact_live_push: true } });
  state.artifact.current_version = 2;
  out.morphed = [await live.apply(2, 1), live.current(2), pages[0]];
  answer = { ok: false, reason: "editing" };
  state.artifact.current_version = 3;
  out.chip = [await live.apply(3, 2), stage.querySelector(".artifact-live-chip")?.textContent.includes("3")];
  state.artifact.current_version = 4;
  out.chip2 = [await live.apply(4, 3), stage.querySelectorAll(".artifact-live-chip").length,
    stage.querySelector(".artifact-live-chip")?.textContent.includes("4")];
  answer = { ok: true, reason: "" };
  stage.querySelector(".artifact-live-chip .button.primary").click();
  await new Promise((r) => setTimeout(r, 60));
  out.updated = [commands.filter((c) => c[0] === "morph").slice(-1)[0], stage.querySelector(".artifact-live-chip"), live.current(4)];
  state.artifact.kind = "react";
  state.artifact.current_version = 5;
  out.react = await live.apply(5, 4);                                 // not a morph kind: a reload
  // the picker
  state.artifact.kind = "page";
  live.togglePick();
  out.pickOn = commands.slice(-1)[0];
  live.detail.onLiveNotice("pick", { selector: "#title", id: "title", tag: "h1", html: "<h1 id=\"title\">Hi</h1>", text: "Hi" });
  const card = stage.querySelector(".artifact-pick-card");
  out.card = [card?.getAttribute("role"), card?.querySelector(".artifact-pick-element")?.textContent, document.activeElement?.className];
  const input = card.querySelector("textarea");
  input.value = "make it blue";
  input.dispatchEvent(new Event("input"));
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await new Promise((r) => setTimeout(r, 20));
  out.asked = asked;
  out.cardGone = stage.querySelector(".artifact-pick-card") === null;
  live.togglePick();
  live.detail.onLiveNotice("pick", { cancel: true });
  out.cancelled = commands.slice(-1)[0];
  live.destroy();
  // what a page may send is checked and cut (artifact_live_notice.js)
  const { liveParams } = await import("/js/components/artifact_live_notice.js");
  out.notices = [liveParams("morphed", { version: "2", ok: 1, reason: "x".repeat(500), extra: 1 }),
    liveParams("pick", { selector: "s".repeat(900), tag: "<img onerror>", html: 5, text: "t", cancel: "yes" }),
    liveParams("pick", { cancel: true, selector: "#a" })];
  // the chat pane's payload carries the element
  const pane = await import("/js/components/artifact_chat_pane.js");
  out.payload = pane.turnPayload({ chatId: "c", text: "x", attachmentIds: [], artifactId: "a1", element: { selector: "#t" } }).artifact_element;
  return out;
}
"""


def test_the_viewer_follows_versions_and_picks():
    out = _evaluate(INTERFACE, VIEWER)
    assert out["stream"] == [2, [["hello", 1], ["version", 2], ["gone", True]]]
    assert out["off"] is None
    assert out["offApply"] is False
    assert out["morphed"] == [True, True, "/api/artifacts/a1/versions/2/page?against=1"]
    assert out["chip"] == [True, True]
    assert out["chip2"] == [True, 1, True]                     # one chip, naming the newest version
    assert out["updated"][0] == ["morph", 4, True] and out["updated"][1] is None and out["updated"][2] is True
    assert out["react"] is False
    assert out["pickOn"] == ["pick", True, False]
    assert out["card"] == ["dialog", "h1#title", "artifact-pick-input"]
    assert out["asked"] == [["In the element h1#title of the page: make it blue", "#title"]]
    assert out["cardGone"] is True
    assert out["cancelled"] == ["pick", False, False]
    assert out["payload"] == {"selector": "#t"}
    morphed, picked, cancelled = out["notices"]
    assert morphed == {"version": 0, "ok": False, "reason": "x" * 200}
    assert len(picked["selector"]) == 400 and picked["tag"] == "" and picked["html"] == "" and "cancel" not in picked
    assert cancelled == {"cancel": True}


VISUAL = r"""
async () => {
  const visual = await import("/js/components/artifact_visual_diff.js");
  localStorage.removeItem(visual.MODE_KEY);
  const out = {};
  out.framed = visual.framedPage("<!doctype html><p>x</p>").startsWith('<!doctype html><meta http-equiv="Content-Security-Policy"');
  const answer = { supported: true, version: 3, against: 2, kind: "page", counts: { added: 1, removed: 1, changed: 1 },
    before: '<!doctype html><body><h1 data-carlegid-diff="change">Old</h1><p data-carlegid-diff="del">gone</p><script>parent.ran=1</script></body>',
    after: '<!doctype html><body><h1 data-carlegid-diff="change">New</h1><p data-carlegid-diff="add">came</p></body>',
    overlay: '<!doctype html><body><h1 data-carlegid-diff="change">New</h1><p data-carlegid-diff="del" aria-hidden="true">gone</p><p data-carlegid-diff="add">came</p></body>',
    styles_changed: true, scripted: true };
  let back = 0;
  const view = visual.renderVisualDiff(answer, { back: () => { back += 1; } });
  const outer = document.createElement("div");          // a scrolling box of the interface around the comparison
  outer.style.cssText = "height:300px;overflow:auto";
  outer.append(view, Object.assign(document.createElement("div"), { style: "height:900px" }));
  document.body.append(outer);
  const loaded = () => Promise.all([...view.querySelectorAll("iframe")].map((f) => (f.contentDocument?.readyState === "complete" && f.contentDocument.body?.children.length
    ? null : new Promise((r) => f.addEventListener("load", r, { once: true })))));
  await loaded();
  const frames = [...view.querySelectorAll("iframe")];
  out.side = [frames.length, frames.map((f) => f.getAttribute("sandbox")), view.querySelector(".artifact-vdiff-legend").textContent,
    view.querySelectorAll(".artifact-vdiff-note").length, Boolean(window.ran)];
  const next = view.querySelector('[aria-label="Next change"]');
  // the interface around the frames never scrolls (live 2026-12-13: scrollIntoView moved the whole panel)
  for (const f of frames) f.style.height = "120px";
  frames[1].contentDocument.body.insertAdjacentHTML("afterbegin", '<div style="height:2000px"></div>');
  const before = [document.scrollingElement.scrollTop, outer.scrollTop];
  next.click();
  await new Promise((r) => setTimeout(r, 400));
  out.still = [before, [document.scrollingElement.scrollTop, outer.scrollTop], frames[1].contentDocument.scrollingElement.scrollTop > 1000];
  next.click(); next.click();
  out.walk = [view.querySelector(".artifact-vdiff-position").textContent,
    frames[0].contentDocument.querySelector(".carlegid-diff-here")?.textContent];
  out.colour = getComputedStyle(frames[1].contentDocument.querySelector("[data-carlegid-diff=add]")).outlineStyle;
  view.querySelector('[data-mode="overlay"]').click();
  await loaded();
  out.overlay = [view.querySelectorAll("iframe").length, localStorage.getItem(visual.MODE_KEY),
    view.querySelector('[data-mode="overlay"]').getAttribute("aria-checked")];
  [...view.querySelectorAll("button")].find((b) => b.textContent === "Source changes").click();
  out.back = back;
  out.unsupported = visual.renderVisualDiff({ supported: false, reason: "kind" }, { back: () => {} }).textContent;
  out.tool = [visual.visualTool({}, { artifact: { id: "a", kind: "react" } }, view, 2, 1, () => {}),
    visual.visualTool({}, { artifact: { id: "a", kind: "page" } }, view, 2, null, () => {}),
    visual.visualTool({}, { artifact: { id: "a", kind: "page" } }, view, 2, 1, () => {})?.textContent];
  return out;
}
"""


def test_the_visual_comparison():
    out = _evaluate(INTERFACE, VISUAL)
    assert out["framed"] is True
    count, sandboxes, legend, notes, ran = out["side"]
    assert count == 2 and sandboxes == ["allow-same-origin", "allow-same-origin"]
    assert legend == "1 added1 removed1 changed" and notes == 2 and ran is False
    assert out["walk"] == ["3 of 3", "gone"]                   # the new page's two marks, then what went
    before, after, scrolled = out["still"]
    assert before == after and scrolled is True               # only the frame's own page scrolls to the change
    assert out["colour"] == "solid"
    assert out["overlay"] == [1, "overlay", "true"]
    assert out["back"] == 1
    assert "drawn by its scripts" in out["unsupported"]
    assert out["tool"] == [None, None, "Compare visually"]


SHELL = ('<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"></head>'
         '<body></body></html>')

# the panel's viewer (as test_artifact_access_browser.py MOUNT), kept (window.viewer), with a fake engine whose record
# can gain a version and the live bridge answered by the test (window.answer: "editing" while the user types, else "ok")
HELD = r"""
async () => {
  for (const name of ["tokens", "layout", "artifacts", "artifacts_live", "artifacts_access"]) {
    const link = document.createElement("link");
    link.rel = "stylesheet"; link.href = `/css/${name}.css`;
    await new Promise((resolve) => { link.onload = resolve; link.onerror = resolve; document.head.append(link); });
  }
  document.body.innerHTML = '<div style="display:flex;height:100vh"><main style="flex:1">chat</main>'
    + '<aside id="artifact-panel" class="artifact-panel" hidden></aside></div><div id="dialog-layer"></div><div id="toast-layer"></div>';
  const { appState } = await import("/js/state/app_state.js");
  appState.set({ config: {} });
  const row = (version) => ({ version, created_at: "2026-11-15T09:00:00Z", author: "assistant", label: "" });
  window.record = { artifact: { id: "a1", title: "Budget 2026", kind: "page", current_version: 3, is_owner: true, url: "/a/a1/" },
    versions: [row(3), row(2), row(1)] };
  const client = { url: (p) => `/none${p}`, authHeaders: () => ({}), withToken: (u) => u,
    async request(path) {
      if (path.includes("/page?against=")) return { morph: true, html: "<p>new</p>", scope: "" };
      if (path.includes("/source")) return { path: "index.html", content: path.includes("version=4") ? "<p>new</p>\n<p>more</p>" : "<p>old</p>" };
      if (path.startsWith("/api/artifacts/a1")) return JSON.parse(JSON.stringify(window.record));
      return {};
    } };
  window.answer = "editing";
  window.commands = [];
  let live = null;
  window.addEventListener("carlegid:artifact-viewer", (event) => { if (event.detail?.onBridge) live = event.detail; });
  const { openArtifactViewer } = await import("/js/components/artifact_viewer.js");
  window.viewer = await openArtifactViewer(client, "a1");
  for (let waited = 0; !live && waited < 15000; waited += 20) await new Promise((resolve) => setTimeout(resolve, 20));
  live.onBridge((event, data) => {                          // the page's side of the live bridge
    window.commands.push([event, data.version, Boolean(data.force)]);
    if (event === "morph") setTimeout(() => live.onLiveNotice("morphed", { version: data.version,
      ok: window.answer === "ok" || Boolean(data.force), reason: window.answer === "ok" || data.force ? "" : "editing" }), 10);
    return true;
  });
  return true;
}
"""

HELD_PROBE = r"""
() => {
  const panel = document.getElementById("artifact-panel");
  const label = panel.querySelector(".artifact-version-label");
  const chip = panel.querySelector(".artifact-live-chip");
  return { label: label?.textContent, title: label?.getAttribute("title"), chip: chip?.textContent || null,
    chipName: chip?.getAttribute("aria-label") || null,
    status: panel.querySelector(".artifact-access-status")?.textContent || "",
    notes: [...document.querySelectorAll("#toast-layer .toast")].map((node) => node.textContent),
    next: panel.querySelector('[aria-label="Next version"]')?.disabled, held: window.viewer.state.held };
}
"""


def test_the_header_names_the_version_the_page_shows_until_update():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            page.set_content(SHELL)
            assert page.evaluate(HELD)
            page.evaluate("""async () => { window.record.artifact.current_version = 4;
              window.record.versions.unshift({ version: 4, created_at: "2026-11-16T09:00:00Z", author: "assistant", label: "" });
              await window.viewer.latest(4); }""")
            page.wait_for_timeout(120)
            held = page.evaluate(HELD_PROBE)
            assert held["label"] == "v3 of 4" and held["title"] == "Version 3", held        # what the page shows
            assert "New version 4" in held["chip"] and held["chipName"] == "New version 4"
            assert held["status"] == "New version 4"                                     # said once, truthfully
            assert not any("v4" in note for note in held["notes"]), held["notes"]        # no "Updated to v4" yet
            assert held["next"] is False and held["held"] == 3                          # the arrow can still show it

            # a later version while the user still types: one chip naming it, the header unchanged
            page.evaluate("""async () => { window.record.artifact.current_version = 5;
              window.record.versions.unshift({ version: 5, created_at: "2026-11-17T09:00:00Z", author: "assistant", label: "" });
              await window.viewer.latest(5); }""")
            page.wait_for_timeout(120)
            later = page.evaluate(HELD_PROBE)
            assert later["label"] == "v3 of 5" and "New version 5" in later["chip"] and later["status"] == "New version 5"
            assert page.evaluate("() => document.querySelectorAll('.artifact-live-chip').length") == 1

            # Update: the page, the header, the live region and the change note move to v5 together
            page.evaluate("() => document.querySelector('.artifact-live-chip .button.primary').click()")
            page.wait_for_timeout(250)
            done = page.evaluate(HELD_PROBE)
            assert page.evaluate("() => window.commands.slice(-1)[0]") == ["morph", 5, True]
            assert done["label"] == "v5 of 5" and done["title"] == "Version 5" and done["chip"] is None, done
            assert done["status"] == "Version 5" and done["held"] == 0
            assert any("Updated to v5" in note for note in done["notes"]), done["notes"]

            # no typing: a new version changes the page in place and everything says v6 at once
            page.evaluate("""async () => { window.answer = "ok"; window.record.artifact.current_version = 6;
              window.record.versions.unshift({ version: 6, created_at: "2026-11-18T09:00:00Z", author: "assistant", label: "" });
              await window.viewer.latest(6); }""")
            page.wait_for_timeout(150)
            moved = page.evaluate(HELD_PROBE)
            assert moved["label"] == "v6 of 6" and moved["chip"] is None and moved["status"] == "Version 6", moved
            browser.close()
    finally:
        server.shutdown()
