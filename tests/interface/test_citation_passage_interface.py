"""
A citation of a document without pages (text, slides, sheets) shows the cited passage, marked, between its neighbours;
one with a page keeps the plain link; when the engine no longer has the passage the document opens. On the real modules
in headless Chromium.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

SCRIPT = r"""
async () => {
  document.body.innerHTML = '<div id="toast-layer"></div><div id="dialog-layer"></div><p id="a">Rent is 950 [1], as signed [2], paid late [3].</p>';
  window.marked = { setOptions() {} }; window.DOMPurify = () => ({ addHook() {}, sanitize: (html) => html });
  const { citationMap, linkCitations } = await import("/js/components/evidence_card.js");
  const asked = [], opened = [];
  window.open = (url) => { opened.push(url); };
  const client = { url: (path) => location.origin + path, withToken: (url) => url, request: async (path) => {
    asked.push(path);
    if (path.includes("gone")) throw new Error("Document not found");
    return { title: "Lease", path: "/h/lease.md", passage: 4, chunks: [3, 4, 5].map((index) => ({ index, text: `text ${index}`, location: `lines ${index}` })) };
  } };
  const cite = (n, page, chunk) => ({ n, page, chunk, path: "/h/lease.md", name: "lease.md", location: "lines 4", excerpt: "" });
  const root = document.getElementById("a");
  linkCitations(root, citationMap({ citations: [cite(1, null, "c4"), cite(2, 7, "c5"), cite(3, null, "gone")] }, client));
  const [text, page, gone] = root.querySelectorAll("a.citation");
  const out = { pageKept: null };
  page.addEventListener("click", (event) => { out.pageKept = !event.defaultPrevented; event.preventDefault(); });
  page.click();
  text.click();
  await new Promise((r) => setTimeout(r, 400));
  const dialog = document.getElementById("dialog-layer");
  out.cited = [...dialog.querySelectorAll(".inspector-chunk.cited pre")].map((node) => node.textContent);
  out.shown = dialog.querySelectorAll(".inspector-chunk").length;
  out.whole = [...dialog.querySelectorAll("a.button")].map((node) => new URL(node.href).pathname);
  gone.click();
  await new Promise((r) => setTimeout(r, 300));
  out.opened = opened.map((url) => new URL(url).pathname);
  out.asked = asked;
  return out;
}
"""


def test_a_citation_without_a_page_shows_its_passage():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(SCRIPT)
            browser.close()
    finally:
        server.shutdown()
    assert out["pageKept"] is True
    assert out["cited"] == ["text 4"] and out["shown"] == 3 and out["whole"] == ["/api/knowledge/open"]
    assert out["asked"] == ["/api/knowledge/passage?chunk_id=c4", "/api/knowledge/passage?chunk_id=gone"]
    assert out["opened"] == ["/api/knowledge/open"]
