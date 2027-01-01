"""
UNS-12: the Gallery page (interface/js/components/gallery_page.js, gallery_view.js) in node with the fake DOM and
engine client of test_artifacts_interface.py: one page request when it opens, tiles under day headings with the kind
counts, the next page from the cursor, filters that start again from the first page, a chat opened in the chat view,
the media viewer stepping through the images and videos; the pure helpers; nothing of it loads at start-up and every
user sees its entry.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
PAGE_SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const NOW = new Date(2026, 10, 24, 12, 0, 0);
const at = (days, hour = 10) => new Date(2026, 10, 24 - days, hour, 0, 0).toISOString();
const FIRST = { next: "c1|x", counts: { chat: 1, image: 2, video: 1, audio: 0, file: 3, artifact: 0, document: 0 }, items: [
  { kind: "image", id: "i1", name: "beach.png", at: at(0, 11), url: "/api/files/i1", thumb: "/api/files/i1?preview=true", chat_id: "c1", chat_title: "Trip", origin: "upload" },
  { kind: "chat", id: "c1", name: "Trip", at: at(0, 9), url: "", thumb: "", chat_id: "c1", pinned: true },
  { kind: "video", id: "v1", name: "waves.mp4", at: at(1), url: "/api/files/v1", thumb: "", chat_id: "c1", chat_title: "Trip", origin: "generated" } ] };
const SECOND = { next: null, counts: null, items: [
  { kind: "image", id: "i2", name: "sunset.png", at: at(9), url: "/api/files/i2", thumb: "/api/files/i2?preview=true", chat_id: null, origin: "generated" } ] };
const answer = (path) => (path.includes("cursor=") ? SECOND : FIRST);
const text = (root) => walk(root).map((n) => n._text || "").join(" ");
const pageRoot = () => walk(document.body).find((n) => n.className.includes("gallery-page"));
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_open_tiles_counts_next_page_and_filters():
    out = run_page("""
const client = fakeClient({ "/api/gallery": answer });
const before = head.children.length;
const { openGalleryPage } = await import("__JS__/components/gallery_page.js");
const afterImport = head.children.length;
const page = await openGalleryPage(client, { now: () => NOW });
const root = pageRoot();
const styles = head.children.map((n) => n.attrs.href);
const tiles = byClass(root, "gallery-tile").map((n) => n.attrs["data-id"]);
const days = byClass(root, "gallery-day").map((n) => n.textContent);
const counts = byClass(root, "gallery-chip").map((n) => n.textContent);
const thumbs = walk(root).filter((n) => n.tagName === "img").map((n) => [n.attrs.src, n.attrs.loading]);
await buttonsNamed(root, "Load more")[0].click();
const afterMore = byClass(root, "gallery-tile").map((n) => n.attrs["data-id"]);
const moreHidden = buttonsNamed(root, "Load more")[0].hidden;
const chip = byClass(root, "gallery-chip").find((n) => n.textContent.startsWith("Videos"));
await chip.click();
const search = byClass(root, "gallery-search-input")[0];
search.value = "  sun "; await search.dispatch("input"); await wait(300);
const period = byClass(root, "gallery-period")[0];
period.value = "week"; await period.dispatch("change");
page.close();
console.log(JSON.stringify({ before, afterImport, styles, tiles, days, counts, thumbs, afterMore, moreHidden,
  calls: client.calls.map((c) => c.path), open: document.body.classList.contains("gallery-page-open") }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/gallery_page.css"]
    assert out["tiles"] == ["i1", "c1", "v1"] and out["days"] == ["Today", "Yesterday"]
    assert out["counts"][:3] == ["Everything7", "Chats1", "Images2"] and "Audio0" in out["counts"]
    assert out["thumbs"] == [["http://engine/api/files/i1?preview=true", "lazy"]]
    assert out["afterMore"] == ["i1", "c1", "v1", "i2"] and out["moreHidden"] is True
    calls = out["calls"]
    assert calls[0] == "/api/gallery?limit=60" and calls[1] == "/api/gallery?cursor=c1%7Cx&limit=60"
    assert calls[2] == "/api/gallery?kind=video&limit=60"
    assert calls[3] == "/api/gallery?kind=video&q=sun&limit=60" and len(calls) == 5      # the search waits for the typing
    assert re.match(r"/api/gallery\?kind=video&q=sun&from=2026-11-1[78]T\d\d%3A00%3A00\.000Z&limit=60$", calls[4])
    assert out["open"] is False


@needs_node
def test_a_chat_opens_in_the_chat_view_and_the_viewer_steps_through_the_media():
    out = run_page("""
const client = fakeClient({ "/api/gallery": answer });
const { openGalleryPage } = await import("__JS__/components/gallery_page.js");
const opened = [];
let closed = 0;
await openGalleryPage(client, { now: () => NOW, onOpenChat: (id) => opened.push(id), onClose: () => { closed += 1; } });
let root = pageRoot();
const tile = (id) => byClass(root, "gallery-tile").find((n) => n.attrs["data-id"] === id);
await byClass(tile("i1"), "gallery-tile-open")[0].click();
const viewer = byClass(root, "gallery-viewer")[0];
const shown = () => walk(viewer).find((n) => ["img", "video", "audio"].includes(n.tagName))?.attrs.src;
const first = [viewer.hidden, shown()];
await buttonsNamed(viewer, "Next")[0].click();
const second = shown();
(docListeners.keydown || []).forEach((h) => h({ key: "ArrowRight", preventDefault() {} }));
const third = shown();
(docListeners.keydown || []).forEach((h) => h({ key: "Escape", preventDefault() {} }));
const hidden = viewer.hidden;
await buttonsNamed(tile("v1"), "Download")[0].click();
await byClass(tile("c1"), "gallery-tile-open")[0].click();
console.log(JSON.stringify({ first, second, third, hidden, opened, closed, windows: window.opened.map((a) => a[0]),
  open: document.body.classList.contains("gallery-page-open") }));
""")
    assert out["first"] == [False, "http://engine/api/files/i1?preview=true"]
    assert out["second"] == "http://engine/api/files/v1" and out["third"] == "http://engine/api/files/i1?preview=true"
    assert out["hidden"] is True
    assert out["windows"] == ["http://engine/api/files/v1?download=true"]
    assert out["opened"] == ["c1"] and out["closed"] == 1 and out["open"] is False


@needs_node
def test_the_pure_helpers():
    out = run_node("""
const view = await import("__JS__/components/gallery_view.js");
const now = new Date(2026, 10, 24, 15, 0, 0);
const custom = view.periodRange("custom", { from: "2026-11-01", to: "2026-11-03" }, now);
console.log(JSON.stringify({
  empty: view.pageQuery({}), full: view.pageQuery({ kind: "image,video", q: " a&b ", from: "F", to: "T", cursor: "x|y", limit: 5 }),
  any: view.periodRange("", {}, now), today: view.periodRange("today", {}, now).from === new Date(2026, 10, 24).toISOString(),
  week: view.periodRange("week", {}, now).from === new Date(2026, 10, 18).toISOString(),
  custom: [custom.from === new Date(2026, 10, 1).toISOString(), custom.to === new Date(2026, 10, 4).toISOString()],
  open: view.periodRange("custom", { to: "2026-11-03" }, now).from,
  days: [view.dayHeading(new Date(2026, 10, 24, 1).toISOString(), now), view.dayHeading(new Date(2026, 10, 23, 23).toISOString(), now),
         view.dayHeading("not a date", now)],
  sources: [view.tileSource({ kind: "image", origin: "upload", chat_title: "Trip" }), view.tileSource({ kind: "chat", archived: true }),
            view.tileSource({ kind: "file", origin: "web" }), view.tileSource({ kind: "document" })],
}));
""")
    assert out["empty"] == "/api/gallery?limit=60"
    assert out["full"] == "/api/gallery?kind=image%2Cvideo&q=a%26b&from=F&to=T&cursor=x%7Cy&limit=5"
    assert out["any"] == {"from": "", "to": ""} and out["today"] and out["week"] and out["custom"] == [True, True]
    assert out["open"] == "" and out["days"] == ["Today", "Yesterday", ""]
    assert out["sources"] == ["Uploaded · in Trip", "Archived chat", "From the web", "Indexed document"]


def test_nothing_of_the_page_loads_at_start_up_and_every_user_has_the_entry():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "gallery_" in name]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "gallery_page" not in html and '<button class="sidebar-link" id="open-gallery" hidden>' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "gallery" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and start_up["Gallery"] == "Galleria"
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./gallery_page\.js"\)', shell)
    assert re.search(r'id: "open-gallery", hash: "#/gallery", everyone: true', shell)       # not the owner's only
    for other in ("training_page.js", "model_arena_page.js", "api_monitor_page.js"):        # opening it closes them
        source = (ROOT / "interface" / "js" / "components" / other).read_text(encoding="utf-8")
        assert "#open-gallery" in re.search(r'const LEAVING = "([^"]*)"', source).group(1)
