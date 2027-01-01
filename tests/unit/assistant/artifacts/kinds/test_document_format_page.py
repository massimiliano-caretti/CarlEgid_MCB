"""The document editor's text colour, highlight colour and alignment (assets/doc_format.js) driven with real clicks and
keys in headless Chrome: what the page does is what Save writes to index.md (doc_markup.py's canonical subset), each
change is undone with Ctrl+Z, and every colour reads in the light and the dark theme. The sanitizer and Save's
converter come on demand with the tools: a reader's page has neither, Save and the .md download wait for them and
never write without them."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.assistant.artifacts.kinds.doc_markup import contrast, variants
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published


def _edit(page, where: str = "main.document p"):
    page.locator('[data-act="edit"]').click()
    page.wait_for_function("document.querySelector('main.document').isContentEditable")
    page.wait_for_function("window.CarlEgidDocFormat")                  # its file, loaded at the first Edit
    page.evaluate("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")
    page.locator(where).first.click()


def _select(page, word: str):
    page.locator("main.document p", has_text=word).first.dblclick(position=_where(page, word))


def _where(page, word: str) -> dict:
    box = page.evaluate("""(word) => { const p = [...document.querySelectorAll('main.document p')].find((n) =>
      n.textContent.includes(word)); const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT); let node;
      while ((node = walker.nextNode())) { const at = node.nodeValue.indexOf(word); if (at >= 0) {
        const r = document.createRange(); r.setStart(node, at); r.setEnd(node, at + word.length);
        const b = r.getBoundingClientRect(), o = p.getBoundingClientRect();
        return { x: b.left - o.left + b.width / 2, y: b.top - o.top + b.height / 2 }; } } }""", word)
    return box


def _save(page) -> str:
    count = len(page.evaluate("window.__log.publish"))
    page.keyboard.press("Control+s")
    page.wait_for_function(f"window.__log.publish.length > {count}", timeout=5000)
    return published(page, "index.md")


def _rgb(hex_colour: str) -> str:
    return "rgb({}, {}, {})".format(*(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5)))


def test_text_colour_highlight_and_alignment_from_the_toolbar_and_keys(tmp_path):
    source = "# Notes\n\nfirst word here\n\nsecond line\n\n- a list item\n"
    with opened(tmp_path, "document", {"index.md": source}, "Notes") as (page, errors):
        _edit(page)
        _select(page, "word")
        page.locator('[data-act="text-colour"]').click()
        pop = page.locator(".doc-colour-pop")
        assert pop.get_attribute("role") == "dialog" and pop.get_attribute("aria-label") == "Text colour"
        assert pop.locator(".doc-swatch").count() == 9
        page.keyboard.press("ArrowRight")                         # the swatches by keys: grey -> red
        assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Red"
        page.keyboard.press("Enter")
        assert pop.count() == 0
        assert "first <span style=\"color: #c5221f\">word</span> here" in _save(page)
        span = page.locator("main.document span", has_text="word")
        assert "--tc-dark: #f28b82" in span.get_attribute("style")          # its dark variant, as the engine writes it
        page.keyboard.press("Control+z")                                     # one native edit: undone at once
        assert page.locator("main.document p span").count() == 0
        page.keyboard.press("Control+Shift+z")
        assert page.locator("main.document p span").count() == 1
        # a highlight colour from the menu, and a custom one
        _select(page, "line")
        page.locator('[data-act="fill-colour"]').click()
        page.get_by_role("button", name="Green").click()
        _select(page, "first")
        page.locator('[data-act="fill-colour"]').click()
        page.locator(".doc-colour-custom input").evaluate(
            "(input) => { input.value = '#ffcc00'; input.dispatchEvent(new Event('change', { bubbles: true })); }")
        markdown = _save(page)
        assert "second <span style=\"background-color: #e6f4ea\">line</span>" in markdown
        assert "<span style=\"background-color: #ffcc00\">first</span>" in markdown
        # Automatic takes the colour away
        _select(page, "word")
        page.locator('[data-act="text-colour"]').click()
        page.get_by_role("button", name="Automatic").click()
        assert "first</span> word here" in _save(page)
        # alignment: keys and buttons, the pressed one follows the caret, undone with Ctrl+Z
        page.locator("main.document p", has_text="second").click()
        page.keyboard.press("Control+Shift+E")
        assert page.locator('[data-act="align-center"]').get_attribute("aria-pressed") == "true"
        assert page.locator('[data-act="align-left"]').get_attribute("aria-pressed") == "false"
        page.locator("main.document h1").click()
        page.keyboard.press("Control+Shift+R")
        markdown = _save(page)
        assert '<div align="right">\n\n# Notes\n\n</div>' in markdown
        assert '<div align="center">\n\nsecond <span style="background-color: #e6f4ea">line</span>\n\n</div>' in markdown
        page.keyboard.press("Control+Shift+J")
        page.keyboard.press("Control+Shift+L")
        page.locator("main.document p", has_text="second").click()
        page.locator('[data-act="align-justify"]').click()
        markdown = _save(page)
        assert "<div align=\"right\">" not in markdown and '<div align="justify">\n\nsecond' in markdown
        page.keyboard.press("Control+z")
        assert '<div align="center">\n\nsecond' in _save(page)
        # Alt+Shift+L / E / R / J too (Chrome claims none of them), named with Google Docs' keys in the tooltips
        assert page.locator('[data-act="align-center"]').get_attribute("title") == \
            "Align center (Ctrl+Shift+E, Alt+Shift+E)"
        assert page.locator('[data-act="align-justify"]').get_attribute(
            "aria-keyshortcuts") == "Control+Shift+J Alt+Shift+J"
        page.locator("main.document p", has_text="second").click()
        page.keyboard.press("Alt+Shift+R")
        assert page.locator('[data-act="align-right"]').get_attribute("aria-pressed") == "true"
        page.locator("main.document h1").click()
        page.keyboard.press("Alt+Shift+E")
        markdown = _save(page)
        assert '<div align="center">\n\n# Notes\n\n</div>' in markdown
        assert '<div align="right">\n\nsecond' in markdown
        page.keyboard.press("Alt+Shift+J")
        assert '<div align="justify">\n\n# Notes' in _save(page)
        page.keyboard.press("Alt+Shift+L")
        page.locator("main.document p", has_text="second").click()
        page.keyboard.press("Alt+Shift+E")
        markdown = _save(page)
        assert "# Notes" in markdown and "justify" not in markdown and '<div align="center">\n\nsecond' in markdown
        # not in a list: the buttons are off there, the keys do nothing
        page.locator("main.document li").click()
        page.wait_for_function("document.querySelector('[data-act=\"align-center\"]').disabled")
        page.keyboard.press("Control+Shift+E")
        assert "- a list item" in _save(page)
        assert errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_colours_read_in_both_themes(tmp_path, scheme):
    source = ('# T\n\n<div align="center">\n\n<span style="color: red">red</span> <span style="color: #ffff00">pale'
              '</span> <span style="background-color: yellow">marked</span> <span style="color: #000080">navy</span>'
              "\n\n</div>\n")
    with opened(tmp_path, "document", {"index.md": source}, "T", color_scheme=scheme) as (page, errors):
        seen = page.evaluate("""() => [...document.querySelectorAll('main.document span')].map((s) => {
            const c = getComputedStyle(s); return [s.textContent, c.color, c.backgroundColor]; })""")
        dark = scheme == "dark"
        expect = {"red": variants("#c5221f")[dark], "pale": variants("#ffff00")[dark], "navy": variants("#000080")[dark]}
        page_bg = "#262624" if dark else "#faf9f5"
        for text, colour, fill in seen:
            if text in expect:
                assert colour == _rgb(expect[text]), text
                assert contrast(expect[text], page_bg) >= 4.5, text
            else:
                assert fill == _rgb(variants("#fef7c3", True)[dark])
        assert page.locator("main.document p").evaluate("(p) => getComputedStyle(p).textAlign") == "center"
        # the editor's own colouring gets the same variants
        assert page.evaluate("window.CarlEgidDocFormat") is None              # a reader's page: not loaded
        assert page.locator('[data-act="text-colour"]').is_disabled()
        page.locator('[data-act="edit"]').click()
        page.wait_for_function("window.CarlEgidDocFormat")
        page.locator("main.document p").click()
        page.keyboard.press("End")
        page.keyboard.press("Shift+Home")
        page.locator('[data-act="text-colour"]').click()
        page.get_by_role("button", name="Purple").click()
        purple = page.evaluate("getComputedStyle(document.querySelector('main.document span[style*=\"--tc-dark\"]'))"
                               ".color")
        assert purple in (_rgb(variants("#7b3fbf")[dark]),)
        assert errors == []


COLOURED = ('# Notes\n\n<div align="center">\n\nfirst <span style="color: #c5221f">word</span> here\n\n</div>\n\n'
            'second <span style="background-color: #e6f4ea">line</span>\n')


def test_a_readers_page_loads_the_sanitizer_only_for_the_md_download(tmp_path):
    with opened(tmp_path, "document", {"index.md": COLOURED}, "Notes") as (page, errors):
        loaded = "[!!window.CarlEgidDocMarkup, !!window.CarlEgidMarkdown, !!window.CarlEgidDocFormat]"
        assert page.evaluate(loaded) == [False, False, False]
        assert page.locator('script[src*="_vendor/carlegid-document-format."]').count() == 0
        page.locator('[data-act="download"]').click()
        with page.expect_download() as got:
            page.locator('.doc-menu [data-menu="md"]').click()               # waits for the file, then downloads
        assert open(got.value.path(), encoding="utf-8").read() == COLOURED
        assert page.evaluate(loaded) == [True, True, True]
        assert page.locator('script[src*="_vendor/carlegid-document-format."]').count() == 1
        assert errors == []


def test_save_waits_for_the_sanitizer_and_never_writes_without_it(tmp_path):
    with opened(tmp_path, "document", {"index.md": COLOURED}, "Notes") as (page, errors):
        bundle = next(Path(tmp_path, "page", "_vendor").glob("carlegid-document-format.*.js"))
        hidden = bundle.with_suffix(".off")
        bundle.rename(hidden)                                                # the file cannot be loaded
        page.locator('[data-act="edit"]').click()
        page.locator("main.document h1").click()
        page.keyboard.press("End")
        page.keyboard.type(" more")
        page.keyboard.press("Control+s")
        page.wait_for_function("document.querySelector('.office-status').textContent.includes('did not load')")
        assert page.locator(".office-status").inner_text() == \
            "Not saved: The editing tools did not load: try again"
        assert page.evaluate("window.__log.publish") == [] and page.locator(".office-dot.on").count() == 1
        page.locator('[data-act="download"]').click()
        page.locator('.doc-menu [data-menu="md"]').click()
        page.wait_for_function("document.querySelector('.doc-note').textContent.includes('did not load')")
        hidden.rename(bundle)                                                # back: asked again, then saved
        markdown = _save(page)
        assert markdown == COLOURED.replace("# Notes", "# Notes more")
        assert page.locator('script[src*="_vendor/carlegid-document-format."]').count() == 1
        assert errors == []
