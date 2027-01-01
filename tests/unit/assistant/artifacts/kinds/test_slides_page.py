"""The slides editor driven with real clicks: the toolbar keeps Save on its row at 1280 px (English and Italian, the
charts and shapes tools loaded), and an image is shown whole until the viewer asks it to fill its frame (saved as
'fit: cover')."""

from __future__ import annotations

import io

import pytest

from tests.unit.assistant.artifacts.kinds.page_driver import opened, published

DECK = """# Deck

A subtitle

---

# Picture
<!-- layout: image-text -->

![Wide](wide.png)

Beside
"""


def _png(width: int, height: int) -> bytes:
    image = pytest.importorskip("PIL.Image")
    out = io.BytesIO()
    image.new("RGB", (width, height), (200, 80, 40)).save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize("locale", ["en-US", "it-IT"])
def test_save_stays_on_the_toolbar_row(tmp_path, locale):
    with opened(tmp_path, "slides", {"slides.md": DECK}, "Deck", locale=locale) as (page, errors):
        page.wait_for_selector('.sl-bar [data-act="save"]', state="visible", timeout=20000)
        page.wait_for_selector(".sl-obj-tools", timeout=20000)                  # with the charts and shapes tools
        tops = page.evaluate("""() => ['undo', 'present', 'save'].map((name) =>
          Math.round(document.querySelector('.sl-bar [data-act="' + name + '"]').getBoundingClientRect().top))""")
        assert tops[0] == tops[1] == tops[2], tops
        assert errors == []


def test_an_image_is_whole_until_it_is_asked_to_fill_its_frame(tmp_path):
    files = {"slides.md": DECK, "wide.png": _png(400, 100)}
    with opened(tmp_path, "slides", files, "Deck") as (page, errors):
        page.wait_for_selector(".sl-thumb-item", timeout=20000)
        page.locator(".sl-thumb-item").nth(1).click()
        image = page.locator(".sl-canvas .sl-figure img")
        assert image.evaluate("node => getComputedStyle(node).objectFit") == "contain"
        page.locator(".sl-canvas .sl-figure").click()
        page.locator(".sl-pop .sl-check input").check()
        assert page.locator(".sl-canvas .sl-figure img").evaluate("node => getComputedStyle(node).objectFit") == "cover"
        page.keyboard.press("Escape")
        page.locator('.sl-bar [data-act="save"]').click()
        page.wait_for_function("window.__log.publish.length > 0", timeout=5000)
        assert "fit: cover" in published(page, "slides.md")
        assert errors == []
