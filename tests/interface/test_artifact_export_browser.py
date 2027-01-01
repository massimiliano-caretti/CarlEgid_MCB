"""
A document's Word and PDF downloads end to end in headless Chrome (skipped without one): the engine's page with the
real runtime bridge in a sandboxed frame, the real interface bridge answering it over a fake engine client. A real
click on the page's Download menu lists what the engine exports, Word asks the viewer's export route for the version
the frame shows and the INTERFACE window saves the file (a real download); a refused export is said in the page and
saves nothing.
"""

from __future__ import annotations

import os
import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.runtime import bridge
from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet
from tests.support.kind_pages import whole

playwright = pytest.importorskip("playwright.sync_api")

SHELL = '<!DOCTYPE html><html><head></head><body></body></html>'
OPEN = r"""
async () => {
  const { VIEWER_EVENT } = await import("/js/components/artifact_bridge.js");
  window.__asked = [];
  const client = { artifactsUrl: "", request: async (path) => {
    window.__asked.push(path);
    if (path.includes("/runtime/capabilities")) return { artifact_id: "a1", declared: ["files"], ask_permission: "unset",
      viewer: { user_id: "u1", display_name: "Owner", is_owner: true } };
    const format = new URL(path, location.href).searchParams.get("format");
    const formats = ["docx", "html", "md", "odt", "pdf", "rtf"];
    if (format === "pdf") return { ok: false, message: "PDF export needs Chrome", formats };
    return { ok: true, filename: "Report." + format, media_type: "application/octet-stream", base64: btoa("PK word"), formats };
  } };
  const frame = document.createElement("iframe");
  frame.sandbox = "allow-scripts";
  frame.style.cssText = "width: 1000px; height: 700px";
  document.body.append(frame);
  frame.src = "/a/a1/v/2/index.html";
  window.dispatchEvent(new CustomEvent(VIEWER_EVENT, { detail: { client, artifact: { id: "a1", title: "Report", current_version: 2 },
    frame, currentFrame: () => frame } }));
  await new Promise((done) => frame.addEventListener("load", done, { once: true }));
}
"""


def test_word_from_the_page_is_saved_by_the_interface(tmp_path):
    built = kinds.render("document", {"index.md": "# Report\n\nBody.\n"}, "Report")
    folder = tmp_path / "a" / "a1" / "v" / "2"
    folder.mkdir(parents=True)
    (folder / "index.html").write_text(bridge.inject(whole(built), "document"), encoding="utf-8")
    (tmp_path / "index.html").write_text(SHELL, encoding="utf-8")
    os.symlink(INTERFACE / "js", tmp_path / "js")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_context(accept_downloads=True).new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/index.html", wait_until="domcontentloaded")
            page.evaluate(OPEN)
            inside = page.frame_locator("iframe")
            inside.locator('[data-act="download"]').click()
            items = inside.locator(".doc-menu [data-menu]")
            items.first.wait_for()
            assert items.evaluate_all("nodes => nodes.map((n) => n.dataset.menu)") == ["md", "html", "docx", "pdf", "print"]
            with page.expect_download() as got:
                inside.locator('.doc-menu [data-menu="docx"]').click()
            assert got.value.suggested_filename == "Report.docx"
            assert open(got.value.path(), "rb").read() == b"PK word"
            said = "(word) => document.querySelector('.doc-note').textContent.includes(word)"
            page.frames[1].wait_for_function(said, arg="Report.docx")
            assert inside.locator(".doc-note").is_visible()                  # a reader sees it, not only an editor
            inside.locator('[data-act="download"]').click()
            inside.locator('.doc-menu [data-menu="pdf"]').click()
            page.frames[1].wait_for_function(said, arg="Chrome")
            asked = [path for path in page.evaluate("window.__asked") if "/export?" in path]
            browser.close()
    finally:
        server.shutdown()
    assert asked == ["/api/artifacts/a1/export?format=&version=2", "/api/artifacts/a1/export?format=docx&version=2",
                     "/api/artifacts/a1/export?format=pdf&version=2"]
    assert errors == []
