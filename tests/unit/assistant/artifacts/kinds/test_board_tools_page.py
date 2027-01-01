"""The board's everyday tools driven with real clicks and keys: a card's details (description in Markdown, checklist
with its progress, due date, labels, comments), the filter bar (text, label, due date), a column's WIP limit with its
warning, archiving and restoring cards; every change kept in the db state; the dialog on a phone in the dark theme."""

from __future__ import annotations

from tests.unit.assistant.artifacts.kinds.page_driver import opened

SOURCE = """# Launch

## To do
- Write the press release #words @2001-03-01
- Book the venue #events
  > Ask for **two** quotes
  - [x] Call the hall
  - [ ] Call the hotel
## In progress
- Design the page #web
## Done
- Pick the name #naming
"""
READY = "document.querySelector('.kb-filter') && document.querySelector('.kb-card .kb-badges')"
STORED = "() => { const d = (window.__log.db.board || {}).state; return d ? d.data : null; }"
SHOWN = "() => [...document.querySelectorAll('.kb-card:not([hidden]) .kb-text')].map((n) => n.textContent)"


def _card(stored, text):
    return next(card for column in stored["columns"] for card in column["cards"] if card["text"] == text)


def _console(page):
    found: list[str] = []
    page.on("console", lambda message: found.append(message.text) if message.type == "error" else None)
    return found


def test_a_cards_details_are_edited_and_kept(tmp_path):
    with opened(tmp_path, "board", {"kanban.md": SOURCE}, "Launch") as (page, errors):
        console = _console(page)
        page.wait_for_function(READY, timeout=20000)
        venue = page.locator(".kb-card", has_text="Book the venue")
        assert venue.locator(".kb-check").inner_text() == "✓ 1/2"             # from kanban.md's indented lines
        venue.locator(".kb-text").click()                                         # a click opens the details
        dialog = page.locator(".kb-dialog")
        assert dialog.is_visible() and dialog.locator(".kb-md strong").inner_text() == "two"
        assert "1 of 2 items done" in dialog.inner_text()
        dialog.locator(".kb-d-list input[type=checkbox]").nth(1).click()          # tick the second item
        assert "2 of 2 items done" in dialog.inner_text()
        dialog.locator(".kb-d-add").click()
        page.keyboard.type("Sign the contract")
        page.keyboard.press("Enter")
        assert dialog.locator(".kb-d-list li").count() == 3
        assert page.evaluate("document.activeElement.className") == "kb-d-add"   # ready for the next item
        dialog.locator(".kb-md").click()                                          # the description, as Markdown
        page.keyboard.press("Control+End")
        page.keyboard.type("\n- a list item with [a link](https://example.org)")
        page.keyboard.press("Control+Enter")
        assert dialog.locator(".kb-md li a").get_attribute("href") == "https://example.org"
        dialog.locator(".kb-d-due").fill("2030-05-04")
        dialog.locator(".kb-d-tags").fill("#events #money")
        dialog.locator(".kb-d-tags").press("Tab")
        dialog.locator(".kb-d-say").click()
        page.keyboard.type("Hall booked for May")
        dialog.locator(".kb-d-post").click()
        assert dialog.locator(".kb-d-comments li p").inner_text() == "Hall booked for May"
        page.keyboard.press("Escape")
        assert page.locator(".kb-dialog").count() == 0
        assert page.evaluate("document.activeElement.textContent").startswith("⠿Book the venue")  # focus back
        stored = _card(page.evaluate(STORED), "Book the venue")
        assert stored["desc"].startswith("Ask for **two** quotes\n- a list item")
        assert [item["done"] for item in stored["checklist"]] == [True, True, False]
        assert stored["due"] == "2030-05-04" and stored["tags"] == ["events", "money"]
        assert stored["comments"][0]["text"] == "Hall booked for May" and stored["comments"][0]["at"]
        assert venue.locator(".kb-comments").inner_text() == "❝ 1"
        page.keyboard.press("o")                                                   # O on a card opens it too
        assert page.locator(".kb-dialog").is_visible()
        page.locator(".kb-shade").click(position={"x": 5, "y": 5})
        assert page.locator(".kb-dialog").count() == 0
        assert errors == [] and console == []


def test_the_filter_bar_hides_what_does_not_match(tmp_path):
    with opened(tmp_path, "board", {"kanban.md": SOURCE}, "Launch") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.locator(".kb-f-text").click()
        page.keyboard.type("quotes")                                              # the description is searched too
        assert page.evaluate(SHOWN) == ["Book the venue"]
        page.locator(".kb-f-clear").click()
        assert len(page.evaluate(SHOWN)) == 4 and not page.locator(".kb-f-clear").is_visible()
        page.locator(".kb-f-tag").select_option("web")
        assert page.evaluate(SHOWN) == ["Design the page"]
        page.locator(".kb-f-tag").select_option("")
        page.locator(".kb-f-due").select_option("late")
        assert page.evaluate(SHOWN) == ["Write the press release"]
        page.locator(".kb-f-due").select_option("none")
        assert page.evaluate(SHOWN) == ["Book the venue", "Design the page", "Pick the name"]
        page.locator(".kb-f-clear").click()
        page.locator(".kb-card").first.focus()                                    # "/" jumps to the search
        page.keyboard.press("/")
        assert page.evaluate("document.activeElement.className") == "kb-f-text"
        assert errors == []


def test_a_wip_limit_warns_when_passed(tmp_path):
    with opened(tmp_path, "board", {"kanban.md": SOURCE}, "Launch") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.locator(".kb-col-menu").nth(0).click()
        page.locator(".kb-menu .kb-menu-item", has_text="Limit of cards (WIP)").click()
        page.keyboard.type("1")
        page.keyboard.press("Enter")
        first = page.locator(".kb-col").nth(0)
        assert "kb-over" in first.get_attribute("class") and first.locator(".kb-n").inner_text().endswith("2/1")
        assert first.locator(".kb-n").get_attribute("aria-label") == "Over the limit of 1 cards"
        assert page.evaluate(STORED)["columns"][0]["wip"] == 1
        background = page.evaluate("getComputedStyle(document.querySelector('.kb-over .kb-n')).backgroundColor")
        assert background == "rgb(179, 38, 30)"
        page.locator(".kb-col-menu").nth(0).click()                               # 2 is within the limit
        page.locator(".kb-menu .kb-menu-item", has_text="Limit of cards (WIP)").click()
        page.keyboard.press("Control+a")
        page.keyboard.type("2")
        page.keyboard.press("Enter")
        assert "kb-over" not in first.get_attribute("class") and first.locator(".kb-n").inner_text() == "2/2"
        assert errors == []


def test_cards_are_archived_and_restored(tmp_path):
    with opened(tmp_path, "board", {"kanban.md": SOURCE}, "Launch") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.locator(".kb-card", has_text="Design the page").click()
        page.locator(".kb-d-archive").click()
        assert "Design the page" not in page.evaluate(SHOWN)
        assert _card(page.evaluate(STORED), "Design the page")["archived"] is True
        assert page.locator(".kb-col").nth(1).locator(".kb-n").inner_text() == "0"
        page.locator(".kb-toast .kb-undo").click()                                # Undo in the note
        assert "Design the page" in page.evaluate(SHOWN)
        assert "archived" not in _card(page.evaluate(STORED), "Design the page")
        page.locator(".kb-card", has_text="Pick the name").click()
        page.locator(".kb-d-archive").click()
        shelf = page.locator(".kb-f-archived")
        assert shelf.inner_text() == "Archived (1)"
        shelf.click()
        assert page.locator(".kb-shelf li").inner_text().startswith("Pick the name")
        page.keyboard.press("Enter")                                              # Restore has the focus
        assert page.locator(".kb-shelf").count() == 0 and not shelf.is_visible()
        assert "Pick the name" in page.evaluate(SHOWN)
        assert "archived" not in _card(page.evaluate(STORED), "Pick the name")
        assert errors == []


def test_the_details_on_a_phone_in_the_dark(tmp_path):
    with opened(tmp_path, "board", {"kanban.md": SOURCE}, "Launch", width=390, height=800,
                color_scheme="dark") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        bar = page.locator(".kb-filter").bounding_box()
        assert bar["width"] <= 390 and page.evaluate("document.documentElement.scrollWidth") <= 390
        page.locator(".kb-card", has_text="Book the venue").click()
        box = page.locator(".kb-dialog").bounding_box()
        assert box["x"] >= 0 and box["width"] <= 390
        surface = page.evaluate("getComputedStyle(document.querySelector('.kb-dialog')).backgroundColor")
        ink = page.evaluate("getComputedStyle(document.querySelector('.kb-d-title')).color")
        assert surface != "rgb(255, 255, 255)" and ink != "rgb(0, 0, 0)"
        page.locator(".kb-d-close").click()
        assert page.locator(".kb-dialog").count() == 0 and errors == []
