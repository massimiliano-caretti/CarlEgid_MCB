"""The document editor's everyday tools driven with real keys and clicks: find and replace (doc_find.js), the table
menu, the insert menu, highlight and the download menu (doc_insert.js), rich paste and images (doc_paste.js). What the
page does is what Save writes to index.md."""

from __future__ import annotations

import base64

from engine.assistant.artifacts.kinds import document
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEElEQVR4nGP4z8AARAwQCgAf7gP9i18U1AAAAABJRU5ErkJggg==")
FILES_ADD = """window.__added = [];
window.addEventListener("DOMContentLoaded", function () {});
(function wait() {
  if (!window.carlegid) { setTimeout(wait, 0); return; }
  window.carlegid.files.add = function (file) { window.__added.push({ name: file.name, type: file.type });
    return Promise.resolve({ url: "https://assets.test/" + file.name }); };
})();"""


def _edit(page, where: str = "main.document h1"):
    page.locator('[data-act="edit"]').click()
    page.wait_for_function("document.querySelector('main.document').isContentEditable")
    page.evaluate("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")   # laid out
    page.locator(where).first.click()
    page.wait_for_function("(sel) => { const s = getSelection(); return s.rangeCount && document.querySelector(sel)"
                           ".contains(s.anchorNode); }", arg=where)
    page.keyboard.press("End")


def _save(page) -> str:
    count = len(page.evaluate("window.__log.publish"))
    page.keyboard.press("Control+s")
    page.wait_for_function(f"window.__log.publish.length > {count}", timeout=5000)
    return published(page, "index.md")


def test_find_and_replace_counts_matches_and_replace_all_is_one_undo(tmp_path):
    source = "# Notes\n\nfoo and Foo and food.\n\n- a foo item\n\n| h |\n| --- |\n| foo |\n"
    with opened(tmp_path, "document", {"index.md": source}, "Notes") as (page, errors):
        page.keyboard.press("Control+f")                               # view mode: find only
        page.keyboard.type("foo")
        assert page.locator(".doc-find .find-count").inner_text() == "1 of 5"
        assert page.locator(".doc-find .find-replace").is_hidden()
        page.locator(".doc-find .find-opt").nth(1).click()              # whole word
        assert page.locator(".doc-find .find-count").inner_text() == "1 of 4"
        page.locator(".doc-find .find-opt").first.click()               # and match case
        assert page.locator(".doc-find .find-count").inner_text() == "1 of 3"
        page.keyboard.press("Escape")
        _edit(page)
        page.keyboard.press("Control+h")
        assert page.locator(".doc-find .find-replace").is_visible()
        page.locator(".doc-find input[type=text]").nth(1).fill("bar")
        page.locator(".doc-find button", has_text="Replace all").click()
        assert page.locator(".doc-find .find-count").inner_text() == "Replaced 3"
        assert "bar and Foo and food." in _save(page)
        page.locator("main.document p").first.click()
        page.keyboard.press("Control+z")                                # the three replacements at once
        assert page.locator("main.document").inner_text().count("foo") == 4
        page.keyboard.press("Control+Shift+z")
        assert page.locator("main.document").inner_text().count("bar") == 3
        page.keyboard.press("Control+h")
        page.locator(".doc-find input[type=text]").first.fill("Foo")
        page.locator(".doc-find input[type=text]").nth(1).fill("Baz")
        page.locator(".doc-find button", has_text="Replace").first.click()
        markdown = _save(page)
        assert "bar and Baz and food." in markdown and "- a bar item" in markdown and "| bar |" in markdown
        assert errors == []


def test_the_table_menu_inserts_deletes_and_aligns(tmp_path):
    source = "# T\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n"
    with opened(tmp_path, "document", {"index.md": source}, "T") as (page, errors):
        _edit(page)
        page.locator("main.document td", has_text="2").click()
        page.locator(".doc-table-btn").click()
        page.locator('.doc-menu [data-menu="row-below"]').click()
        page.keyboard.type("new")
        page.locator("main.document td", has_text="1").click()
        page.locator(".doc-table-btn").click()
        page.locator('.doc-menu [data-menu="col-right"]').click()
        page.keyboard.type("x")
        page.locator("main.document th", has_text="B").click(button="right")      # the context menu
        page.locator('.doc-menu [data-menu="align-center"]').click()
        markdown = _save(page)
        assert "| A |   | B |\n| --- | --- | :-: |\n| 1 | x | 2 |\n|   |   | new |\n| 3 |   | 4 |" in markdown
        page.locator("main.document td", has_text="3").click()
        page.locator(".doc-table-btn").click()
        page.locator('.doc-menu [data-menu="delete-row"]').click()
        assert page.locator("main.document tbody tr").count() == 2
        page.keyboard.press("Control+z")                                # one native edit
        assert page.locator("main.document tbody tr").count() == 3
        page.locator("main.document th", has_text="A").click()
        page.locator('[data-act="table"]').click()                       # the toolbar's Table button, in a table
        page.locator('.doc-menu [data-menu="delete-col"]').click()
        assert page.locator("main.document th").count() == 2
        assert errors == []


def test_insert_menu_headings_highlight_and_footnote(tmp_path):
    with opened(tmp_path, "document", {"index.md": "# Title\n\n## Intro\n\nSome words here.\n"}, "Title") as (page, errors):
        _edit(page, "main.document p")
        page.keyboard.press("Enter")
        page.keyboard.type("Deep")
        page.locator('[data-act="block"]').select_option("h4")
        page.keyboard.press("End")
        page.keyboard.press("Enter")
        page.locator('[data-act="insert"]').click()
        page.locator('.doc-menu [data-menu="toc"]').click()
        assert page.locator("main.document nav.toc li").all_inner_texts() == ["Intro", "Deep"], \
            page.evaluate("document.querySelector('main.document').innerHTML")
        page.locator('[data-act="insert"]').click()
        page.locator('.doc-menu [data-menu="pagebreak"]').click()
        page.locator('[data-act="insert"]').click()
        page.locator('.doc-menu [data-menu="hr"]').click()
        page.locator("main.document p", has_text="Some words").click()
        page.keyboard.press("End")
        page.locator('[data-act="insert"]').click()
        page.locator('.doc-menu [data-menu="footnote"]').click()
        page.locator(".doc-pop input").fill("The source.")
        page.keyboard.press("Enter")
        page.keyboard.press("Home")
        page.keyboard.press("Control+Shift+ArrowRight")                 # selects "Some"
        page.locator('[data-act="highlight"]').click()
        page.keyboard.press("End")
        page.keyboard.press("Enter")
        page.keyboard.type("## Later")
        markdown = _save(page)
        assert "==Some== words here.[^1]" in markdown
        assert "#### Deep\n\n[TOC]\n\n\\pagebreak\n\n---" in markdown
        assert markdown.rstrip().endswith("[^1]: The source.")
        assert page.locator("main.document nav.toc li").all_inner_texts() == ["Intro", "Later", "Deep"]
        rendered = document.render_page(markdown)
        assert 'data-toc' in rendered and 'class="fn-ref"' in rendered and "data-pagebreak" in rendered
        assert "<h4" in rendered and "<mark>" in rendered
        assert errors == []


def test_rich_paste_keeps_structure_and_drops_scripts_and_remote_images(tmp_path):
    html = ('<meta charset="utf-8"><b style="font-weight:normal" id="docs-internal-guid-1"><h2>Pasted</h2>'
            '<p><span style="font-weight:700">bold</span> and <i>it</i> <a href="https://example.org">link</a>'
            '<a href="javascript:alert(1)">bad</a></p><ul><li>one</li><li>two</li></ul>'
            '<table><tr><th>K</th><th style="text-align:right">V</th></tr><tr><td>a</td><td>1</td></tr></table>'
            '<script>window.__pwned = 1</script><img src="https://tracker.test/x.png" alt="pic"'
            ' onerror="window.__pwned = 2"></b>')
    with opened(tmp_path, "document", document.blank("P"), "P", permissions=["clipboard-read", "clipboard-write"]) \
            as (page, errors):
        fetched = []
        page.on("request", lambda request: fetched.append(request.url) if "tracker" in request.url else None)
        _edit(page)
        page.keyboard.press("Enter")
        page.evaluate("""html => navigator.clipboard.write([new ClipboardItem({
            "text/html": new Blob([html], {type: "text/html"}), "text/plain": new Blob(["plain"], {type: "text/plain"})})])""", html)
        page.keyboard.press("Control+v")
        markdown = _save(page)
        assert "## Pasted" in markdown and "**bold** and *it* [link](https://example.org/)bad" in markdown
        assert "- one\n- two" in markdown and "| K | V |\n| --- | --: |\n| a | 1 |" in markdown
        assert "[pic](https://tracker.test/x.png)" in markdown
        assert page.evaluate("window.__pwned") is None and fetched == []
        page.keyboard.press("Control+Shift+v")                          # plain text
        assert "plain" in _save(page)
        assert errors == []


def test_images_upload_paste_drop_and_alt_text(tmp_path):
    (tmp_path / "pic.png").write_bytes(PNG)
    with opened(tmp_path, "document", document.blank("I"), "I", permissions=["clipboard-read", "clipboard-write"]) \
            as (page, errors):
        page.add_init_script(FILES_ADD)
        page.reload()
        _edit(page)
        page.keyboard.press("Enter")
        page.locator('[data-act="image"]').click()
        page.locator(".doc-pop label input").nth(1).fill("A chart")
        with page.expect_file_chooser() as chooser:
            page.locator(".doc-upload").click()
        chooser.value.set_files(str(tmp_path / "pic.png"))
        page.wait_for_selector('main.document img[src="https://assets.test/pic.png"]')
        assert page.evaluate("window.__added") == [{"name": "pic.png", "type": "image/png"}]
        page.locator('main.document img[src="https://assets.test/pic.png"]').click()
        page.locator(".doc-pop input").fill("Sales by month")
        page.keyboard.press("Enter")
        page.keyboard.press("End")
        page.evaluate("""b64 => navigator.clipboard.write([new ClipboardItem({"image/png":
            new Blob([Uint8Array.from(atob(b64), c => c.charCodeAt(0))], {type: "image/png"})})])""",
                      base64.b64encode(PNG).decode())
        page.locator("main.document h1").click()
        page.keyboard.press("End")
        page.keyboard.press("Control+v")
        page.wait_for_function("window.__added.length === 2")
        page.evaluate("""b64 => { const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
            const dt = new DataTransfer(); dt.items.add(new File([bytes], "dropped.png", {type: "image/png"}));
            const p = document.querySelector("main.document h1"), r = p.getBoundingClientRect();
            p.dispatchEvent(new DragEvent("drop", {dataTransfer: dt, bubbles: true, cancelable: true,
                                                   clientX: r.right - 2, clientY: r.top + 4})); }""",
                      base64.b64encode(PNG).decode())
        page.wait_for_selector('main.document img[src="https://assets.test/dropped.png"]')
        markdown = _save(page)
        assert "![Sales by month](https://assets.test/pic.png)" in markdown
        assert "![dropped](https://assets.test/dropped.png)" in markdown and markdown.count("![") == 3
        page.keyboard.press("Control+z")
        assert errors == []


def test_image_without_an_asset_store_goes_in_the_document(tmp_path):
    (tmp_path / "pic.png").write_bytes(PNG)
    with opened(tmp_path, "document", document.blank("I"), "I") as (page, errors):
        _edit(page)
        page.locator('[data-act="image"]').click()
        with page.expect_file_chooser() as chooser:
            page.locator(".doc-upload").click()
        chooser.value.set_files(str(tmp_path / "pic.png"))
        page.wait_for_selector('main.document img[src^="data:image/png"]')
        markdown = _save(page)
        assert "![pic](data:image/png;base64," in markdown
        assert 'src="data:image/png;base64,' in document.render_page(markdown)
        assert errors == []


def test_download_menu_and_phone_dark_layout(tmp_path):
    source = "# Report\n\nBody text.\n"
    with opened(tmp_path, "document", {"index.md": source}, "Report", width=390, height=800,
                color_scheme="dark") as (page, errors):
        page.locator('[data-act="download"]').click()
        with page.expect_download() as got:
            page.locator('.doc-menu [data-menu="md"]').click()
        assert got.value.suggested_filename == "Report.md"
        assert open(got.value.path(), encoding="utf-8").read() == source
        page.locator('[data-act="download"]').click()
        with page.expect_download() as got:
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
        html = open(got.value.path(), encoding="utf-8").read()
        assert "<h1" in html and "Body text." in html and "<script" not in html and "role=\"toolbar\"" not in html
        _edit(page)
        page.keyboard.press("Control+h")
        box = page.locator(".doc-find").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        bar = page.locator(".doc-bar").bounding_box()
        assert bar["width"] <= 390
        assert errors == []


EXPORTS = """window.__exports = [];
(function wait() {
  if (!window.carlegid) { setTimeout(wait, 0); return; }
  window.carlegid.exportFormats = function () { return Promise.resolve(["docx", "html", "md", "odt", "pdf", "rtf"]); };
  window.carlegid.export = function (format) {
    window.__exports.push(format);
    return format === "pdf" ? Promise.reject(new Error("PDF export needs Chrome")) : Promise.resolve({ name: "Report." + format });
  };
})();"""
ALONE = """(function wait() {
  if (!window.carlegid) { setTimeout(wait, 0); return; }
  window.carlegid.exportFormats = function () { return Promise.reject(new Error("Open this page in CarlEgid")); };
})();"""


def _menu(page) -> list[str]:
    page.locator('[data-act="download"]').click()
    page.wait_for_selector(".doc-menu")
    return page.locator(".doc-menu [data-menu]").evaluate_all("nodes => nodes.map((n) => n.dataset.menu)")


def test_word_and_pdf_come_from_the_engine_through_the_bridge(tmp_path):
    with opened(tmp_path, "document", {"index.md": "# Report\n\nBody text.\n"}, "Report") as (page, errors):
        page.add_init_script(EXPORTS)
        page.reload()
        assert _menu(page) == ["md", "html", "docx", "pdf", "print"]
        assert page.locator('.doc-menu [data-menu="docx"]').inner_text() == "Word document (.docx)"
        page.locator('.doc-menu [data-menu="docx"]').click()
        page.wait_for_function("document.querySelector('.doc-note').textContent.includes('Report.docx')")
        assert page.locator(".doc-note").inner_text() == "Downloaded Report.docx"
        _menu(page)
        page.keyboard.press("ArrowDown")                                   # by keyboard: md, html, docx, pdf
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('.doc-note').textContent.includes('Chrome')")
        assert page.evaluate("window.__exports") == ["docx", "pdf"]         # the engine's refusal is said as it is
        _edit(page, "main.document p")
        page.keyboard.type(" More.")
        _menu(page)
        page.locator('.doc-menu [data-menu="docx"]').click()                # unsaved: saved first, then made
        page.wait_for_function("window.__exports.length === 3")
        assert "More." in published(page, "index.md")
        assert page.evaluate("window.__exports") == ["docx", "pdf", "docx"]
        assert errors == []


def test_no_engine_exports_without_a_working_bridge(tmp_path):
    with opened(tmp_path, "document", {"index.md": "# Report\n"}, "Report") as (page, errors):
        page.add_init_script(ALONE)                                         # a page opened alone: the call refuses
        page.reload()
        assert _menu(page) == ["md", "html", "print"]
        assert errors == []
    with opened(tmp_path / "bare", "document", {"index.md": "# Report\n"}, "Report", bridge=False) as (page, errors):
        assert _menu(page) == ["md", "html", "print"]                       # no bridge at all
        assert errors == []
    exported = document.EXPORTS["html"].run({"index.md": b"# Report\n"}, "Report").content.decode("utf-8")
    assert 'data-act="download"' not in exported and "exportFormats" not in exported
