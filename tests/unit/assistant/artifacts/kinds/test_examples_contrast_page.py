"""
Every line of text in the examples' own code reads at 4.5:1 or more on its background, in the light and the dark
theme, measured in headless Chrome (the AppliCE audit of 2026-12-22): the focus timer's mode buttons (a tint on the
surface, 3.94:1) and its Start button, the flashcards' white buttons (4.05:1), the tic-tac-toe status and score and the word counter's labels (a soft grey on
the paper, 3.49:1 and 3.86:1), the tic-tac-toe O and X in the dark. The theme's own secondary grey reads on its
lighter panels too (--muted on --grid was 3.97:1 in the light theme): a component that puts the one on the other is
readable without picking a colour of its own.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.examples import BY_NAME, source
from engine.assistant.artifacts.kinds.theme import DARK_COLOURS, LIGHT_COLOURS
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors
from tests.unit.assistant.artifacts.kinds.test_theme_contrast import ratio

playwright = pytest.importorskip("playwright.sync_api")

# (the text, its contrast, the ratio it needs) of every element with text of its own (SVG left out: a fill, not a
# colour), against the first opaque background behind it (any CSS colour, through a canvas); WCAG's large text (24 px,
# or 18.66 px bold) needs 3:1, the rest 4.5:1
TEXTS = """() => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d');
  const rgb = (c) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1);
    const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3]]; };
  const lum = (c) => { const [r, g, b] = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
    return .2126 * r + .7152 * g + .0722 * b; };
  const own = (e) => [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
  return [...document.body.querySelectorAll('*')].filter(e => own(e) && !e.closest('svg') && e.offsetParent !== null
      && !['SCRIPT', 'STYLE'].includes(e.tagName)).map((e) => {
    let back = e, bg = [0, 0, 0, 0];
    while (back && (bg = rgb(getComputedStyle(back).backgroundColor))[3] < 200) back = back.parentElement;
    if (!back) bg = rgb(getComputedStyle(document.documentElement).backgroundColor);
    if (bg[3] < 200) bg = [255, 255, 255, 255];
    const a = lum(rgb(getComputedStyle(e).color)), b = lum(bg);
    const style = getComputedStyle(e), px = parseFloat(style.fontSize), bold = parseInt(style.fontWeight, 10) >= 700;
    const need = px >= 24 || (bold && px >= 18.66) ? 3 : 4.5;
    return [e.textContent.trim().slice(0, 40), Math.round((Math.max(a, b) + .05) / (Math.min(a, b) + .05) * 100) / 100, need];
  });
}"""


def _texts(chrome, index, scheme, play=None) -> list:
    page = chrome.new_page(viewport={"width": 1100, "height": 800}, color_scheme=scheme, locale="en-US")
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_timeout(700)
    if play:
        play(page)
    found = page.evaluate(TEXTS)
    page.close()
    assert errors == []
    return found


def _tic_tac_toe(page):
    for _ in range(5):                                    # X in the first free square each time: the computer wins
        free = page.locator(".cell:enabled")
        if not free.count():
            break
        free.first.click()
    assert page.locator(".cell.win").count() == 3        # the winning line on its own tint


def _focus_timer(page):
    page.get_by_role("button", name="Short break").click()
    page.wait_for_timeout(400)                            # its colours' transition over


def _flashcard(page):
    page.get_by_text("Tap to reveal the answer").click()


def _flashcards_done(page):
    for _ in range(6):
        page.get_by_text("Tap to reveal the answer").click()
        page.get_by_role("button", name="I knew it").click()
    page.get_by_role("button", name="Study again").wait_for()


@pytest.mark.parametrize("name, play", [("focus_timer", None), ("focus_timer", _focus_timer),
                                        ("tic_tac_toe", _tic_tac_toe), ("word_counter", None),
                                        ("flashcards", _flashcard), ("flashcards", _flashcards_done)])
def test_every_text_of_the_examples_reads(tmp_path, name, play):
    example = BY_NAME[name]
    if example.kind == "page":                            # a plain page is served as it is
        index = tmp_path / name / "index.html"
        index.parent.mkdir(parents=True)
        index.write_text(source(name)["index.html"], encoding="utf-8")
    else:
        index = render(tmp_path / name, example.kind, source(name), example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            for scheme in ("light", "dark"):
                found = _texts(chrome, index, scheme, play)
                assert len(found) >= 3, found
                low = [entry for entry in found if entry[1] < entry[2]]
                assert not low, (scheme, low)
        finally:
            chrome.close()


def test_the_theme_greys_read_on_its_panels():
    for colours in (LIGHT_COLOURS, DARK_COLOURS):
        for grey in ("muted", "ink-2"):
            for back in ("bg", "surface", "grid", "code-bg"):
                assert ratio(colours[grey], colours[back]) >= 4.5, (grey, back, ratio(colours[grey], colours[back]))
