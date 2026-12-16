"""The document editor driven with real keys and clicks (doc_editor.js + md_convert.js): what is typed is what Save
writes to index.md. Lists made from a paragraph, Enter in a code block, inline code, Tab between table cells and
Markdown typed at the start of a line."""

from __future__ import annotations

from engine.assistant.artifacts.kinds import document
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published


def _start(page):
    page.locator('[data-act="edit"]').click()
    page.locator("main.document h1").click()
    page.keyboard.press("End")
    page.keyboard.press("Enter")


def _save(page) -> str:
    page.keyboard.press("Control+s")
    page.wait_for_function("window.__log.publish.length > 0", timeout=5000)
    return published(page, "index.md")


def test_a_list_made_from_a_new_line_is_saved_as_a_list(tmp_path):
    with opened(tmp_path, "document", document.blank("Notes"), "Notes") as (page, errors):
        _start(page)
        page.locator('[data-cmd="insertUnorderedList"]').click()
        page.keyboard.type("alpha")
        page.keyboard.press("Enter")
        page.keyboard.type("beta")
        assert page.locator("main.document p ul").count() == 0          # never a list inside a paragraph
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
        page.keyboard.type("gamma")
        page.locator('[data-cmd="insertOrderedList"]').click()
        assert "- alpha\n- beta\n\n1. gamma" in _save(page)
        assert errors == []


def test_code_blocks_inline_code_and_table_cells(tmp_path):
    with opened(tmp_path, "document", document.blank("Notes"), "Notes") as (page, errors):
        _start(page)
        page.keyboard.type("x = 1")
        page.locator('[data-act="codeblock"]').click()
        page.keyboard.press("End")
        page.keyboard.press("Enter")
        page.keyboard.type("y = 2")
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")                                     # the empty last line leaves the block
        page.keyboard.type("call fn")
        page.keyboard.down("Shift")
        for _ in range(2):
            page.keyboard.press("ArrowLeft")
        page.keyboard.up("Shift")
        page.locator('[data-act="code"]').click()
        page.keyboard.type(" now")
        page.keyboard.press("Enter")
        page.locator('[data-act="table"]').click()
        page.locator(".table-grid button").nth(7).click()               # 2 rows x 2 columns
        page.locator("main.document td").first.click()
        page.keyboard.type("a1")
        for key, text in (("Tab", "b1"), ("Tab", "a2"), ("Shift+Tab", "B1")):    # the last Tab adds a row
            page.keyboard.press(key)
            page.keyboard.type(text)
        markdown = _save(page)
        assert "```\nx = 1\ny = 2\n```\n\ncall `fn` now" in markdown
        assert "​" not in markdown
        assert "| Column 1 | Column 2 |\n| --- | --- |\n| a1 | B1 |\n| a2 |   |" in markdown
        assert page.locator("main.document tbody tr").count() == 2
        assert errors == []


def test_markdown_typed_at_a_line_start_becomes_the_block(tmp_path):
    with opened(tmp_path, "document", document.blank("Notes"), "Notes") as (page, errors):
        _start(page)
        for line in ("## Plan", "- first", ""):
            page.keyboard.type(line)
            page.keyboard.press("Enter")
        page.keyboard.type("A note[^1] with <b>raw</b> text")
        page.keyboard.press("Enter")
        for line in ("3. third", "", "> quoted", ""):
            page.keyboard.type(line)
            page.keyboard.press("Enter")
        page.keyboard.type("```")
        page.keyboard.type("code")
        assert page.locator("main.document h2").inner_text() == "Plan"
        markdown = _save(page)
        assert "## Plan\n\n- first\n\nA note[^1] with <b>raw</b> text\n\n3. third\n\n> quoted\n\n```\ncode\n```" in markdown
        assert errors == []


def test_saving_an_untouched_rich_document_keeps_its_markdown(tmp_path):
    source = ("# Rich\n\nA footnote[^1], raw <details>, an image ![alt](images/pic.png \"Title\") and a "
              "[link](https://example.org \"Tip\").\n\n1\\. not a list\n\n\\## not a heading\n\n[^1]: The note.\n")
    with opened(tmp_path, "document", {"index.md": source}, "Rich") as (page, errors):
        page.locator('[data-act="edit"]').click()
        page.locator("main.document h1").click()
        page.keyboard.press("End")
        page.keyboard.type("!")
        assert _save(page) == source.replace("# Rich", "# Rich!")
        assert errors == []
