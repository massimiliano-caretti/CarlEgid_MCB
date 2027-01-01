"""The board page driven with real clicks and keys: columns added, renamed, moved and deleted (at once when empty,
after a confirmation when not, Undo either way) and kept in the db like the cards; counts and tags readable (WCAG AA)
in both themes; the key hint not shown on a narrow screen."""

from __future__ import annotations

from tests.unit.assistant.artifacts.kinds.page_driver import opened

SOURCE = """# Launch

## To do
- Write the press release #words @2027-03-01
- Book the venue #events
## In progress
- Design the page #web
## Done
- Pick the name #naming
"""
READY = "document.querySelector('.kb-col-menu')"
TITLES = "() => [...document.querySelectorAll('.kb-col h2')].map((h) => h.textContent)"
STORED = "() => { const d = (window.__log.db.board || {}).state; return d ? d.data : null; }"
CONTRAST = r"""() => {
  function rgb(text) {
    const n = text.match(/[\d.]+/g).map(Number);
    return text.startsWith("color(") ? n.slice(0, 3).map((v) => v * 255) : n.slice(0, 3);
  }
  function lum(c) {
    const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  return [...document.querySelectorAll('.kb-n, .kb-tag')].map((node) => {
    const style = getComputedStyle(node), a = lum(rgb(style.color)), b = lum(rgb(style.backgroundColor));
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });
}"""


def _menu(page, column: int, item: str):
    page.locator(".kb-col-menu").nth(column).click()
    page.locator(".kb-menu .kb-menu-item", has_text=item).click()


def test_columns_are_added_renamed_moved_and_deleted(tmp_path):
    with opened(tmp_path, "board", {"kanban.md": SOURCE}, "Launch") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.locator(".kb-add-col").click()                                  # add
        page.keyboard.type("Review")
        page.keyboard.press("Enter")
        assert page.evaluate(TITLES) == ["To do", "In progress", "Done", "Review"]
        page.locator(".kb-col h2").nth(1).dblclick()                         # rename with a double click
        page.keyboard.press("Control+a")
        page.keyboard.type("Doing now")
        page.keyboard.press("Enter")
        assert page.evaluate(TITLES)[1] == "Doing now"
        _menu(page, 3, "Move left")                                          # move
        assert page.evaluate(TITLES) == ["To do", "Doing now", "Review", "Done"]
        assert page.evaluate("document.activeElement.closest('.kb-col').querySelector('h2').textContent") == "Review"
        page.keyboard.press("Enter")                                         # the focused ⋯ opens the menu
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")                                         # Move left again
        assert page.evaluate(TITLES) == ["To do", "Review", "Doing now", "Done"]

        _menu(page, 1, "Delete the column")                                  # an empty column: deleted at once
        assert page.evaluate(TITLES) == ["To do", "Doing now", "Done"]
        page.locator(".kb-toast .kb-undo").click()
        assert page.evaluate(TITLES) == ["To do", "Review", "Doing now", "Done"]

        _menu(page, 2, "Delete the column")                                  # with cards: asked first
        assert "Delete Doing now with its cards (1)?" in page.locator(".kb-menu").inner_text()
        page.locator(".kb-menu .kb-menu-item", has_text="Cancel").click()
        assert page.locator(".kb-menu").count() == 0 and len(page.evaluate(TITLES)) == 4
        _menu(page, 2, "Delete the column")
        page.locator(".kb-menu .kb-danger").click()
        assert page.evaluate(TITLES) == ["To do", "Review", "Done"]
        stored = page.evaluate(STORED)                                       # kept like the cards
        assert [column["title"] for column in stored["columns"]] == ["To do", "Review", "Done"]
        assert stored["goneCols"] == ["doing"] and stored["arranged"] is True
        assert "Design the page" not in page.locator(".kb-board").inner_text()
        page.locator(".kb-toast .kb-undo").click()
        assert page.evaluate(TITLES) == ["To do", "Review", "Doing now", "Done"]
        assert "Design the page" in page.locator(".kb-board").inner_text()
        assert [column["title"] for column in page.evaluate(STORED)["columns"]] == ["To do", "Review", "Doing now", "Done"]

        page.locator(".kb-col-menu").nth(0).click()                          # Escape closes the menu, focus back
        page.keyboard.press("Escape")
        assert page.locator(".kb-menu").count() == 0
        assert page.evaluate("document.activeElement.className") == "kb-col-menu"

        card = page.locator(".kb-card", has_text="Book the venue").bounding_box()   # a mouse drag still lands
        target = page.locator(".kb-col").nth(1).locator(".kb-cards").bounding_box()
        page.mouse.move(card["x"] + 40, card["y"] + 12)
        page.mouse.down()
        for step in range(1, 11):
            page.mouse.move(card["x"] + 40 + (target["x"] + 60 - card["x"] - 40) * step / 10,
                            card["y"] + 12 + (target["y"] + 20 - card["y"] - 12) * step / 10)
        page.mouse.up()
        assert "Book the venue" in page.locator(".kb-col").nth(1).inner_text()
        assert errors == []


def test_counts_and_tags_are_readable_and_the_key_hint_is_for_keyboards(tmp_path):
    for scheme in ("light", "dark"):
        with opened(tmp_path / scheme, "board", {"kanban.md": SOURCE}, "Launch", color_scheme=scheme) as (page, errors):
            page.wait_for_function(READY, timeout=20000)
            ratios = page.evaluate(CONTRAST)
            assert len(ratios) == 7 and min(ratios) >= 4.5, (scheme, ratios)
            assert page.locator(".kb-keys").is_visible() and errors == []
    with opened(tmp_path / "phone", "board", {"kanban.md": SOURCE}, "Launch", width=390, height=800) as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        assert not page.locator(".kb-keys").is_visible() and errors == []
