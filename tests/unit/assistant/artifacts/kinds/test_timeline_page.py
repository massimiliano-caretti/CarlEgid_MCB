"""The timeline page driven with real clicks and keys: the first view and Fit show every event of a crowded span
(no event off screen, no scrolling needed), dates on the cards in the viewer's language with the ISO form kept, and the
arrow keys show the focused event's text."""

from __future__ import annotations

from tests.unit.assistant.artifacts.kinds.page_driver import opened

SOURCE = """# The Space Race

## Ideas
1903 | Rocket equation | The formula #science
1926-03-16 | First liquid-fuel rocket | Flies for 2.5 seconds #rockets

## Soviet Union
1957-10-04 | Sputnik 1 | The first satellite #satellites
1957-11-03 | Laika on Sputnik 2 | The first animal in orbit #crew
1961-04-12 | First person in space | 108 minutes in orbit #crew
1963-06-16 | First woman in space | #crew
1965-03-18 | First spacewalk | 12 minutes outside #crew

## United States
1958-07-29 | NASA is founded | #agencies
1961–1972 | Apollo programme | Seventeen missions #moon
1962-02-20 | First orbit | #crew
1969-07-20 | Apollo 11 lands on the Moon | The Sea of Tranquillity #moon
1970-04 | Apollo 13 | The crew comes home safely #moon
1972-12 | Apollo 17 | The last people on the Moon, so far #moon
"""
READY = "document.querySelector('.tl-axis .tl-pt')"
SEEN = """() => { const r = document.querySelector('.tl-axis').getBoundingClientRect();
  const cards = [...document.querySelectorAll('.tl-axis .tl-pt, .tl-axis .tl-bar')];
  return [cards.length, cards.filter((c) => { const b = c.getBoundingClientRect();
    return b.left >= r.left - 1 && b.right <= r.right + 1 && b.top >= r.top && b.bottom <= r.bottom; }).length]; }"""


def test_the_whole_span_shows_and_fit_brings_it_back(tmp_path):
    with opened(tmp_path, "timeline", {"timeline.md": SOURCE}, "Space") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        assert page.evaluate(SEEN) == [13, 13]
        assert page.evaluate("(() => { const a = document.querySelector('.tl-axis'); "
                             "return a.scrollWidth <= a.clientWidth; })()")
        page.locator(".tl-zoom-in").click()
        page.locator(".tl-zoom-in").click()
        assert page.evaluate(SEEN)[1] < 13
        page.locator(".tl-fit").click()
        assert page.evaluate(SEEN) == [13, 13]
        assert errors == []


def test_dates_in_the_viewers_language_and_arrows_show_the_text(tmp_path):
    with opened(tmp_path, "timeline", {"timeline.md": SOURCE}, "Space", locale="it-IT") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        sputnik = page.locator(".tl-pt", has_text="Sputnik 1").locator("time")
        assert sputnik.inner_text() == "4 ott 1957" and sputnik.get_attribute("datetime") == "1957-10-04"
        assert page.locator(".tl-pt", has_text="Apollo 13").locator("time").inner_text() == "apr 1970"
        assert page.locator(".tl-pt", has_text="Rocket equation").locator("time").inner_text() == "1903"
        page.locator(".tl-pt", has_text="Sputnik 1").click()
        detail = page.locator(".tl-detail")
        assert "The first satellite" in detail.inner_text()
        page.keyboard.press("ArrowRight")
        assert page.evaluate("document.activeElement.textContent").endswith("Laika on Sputnik 2")
        assert "The first animal in orbit" in detail.inner_text() and "3 nov 1957" in detail.inner_text()
        page.keyboard.press("Enter")                                          # Enter keeps it shown
        assert detail.is_visible()
        page.keyboard.press("Escape")
        assert not detail.is_visible()
        assert errors == []
    with opened(tmp_path / "phone", "timeline", {"timeline.md": SOURCE}, "Space", locale="it-IT", width=390) as (page, errors):
        page.wait_for_function("document.querySelector('.tl-ev time[datetime]')", timeout=20000)
        assert "4 ott 1957" in page.locator(".tl-list").inner_text() and errors == []
