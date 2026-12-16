"""
The quiz player's new steps and settings (assets/quiz.js, kinds/quiz.py), in headless Chrome with real mouse, keyboard
and touch events: a matching answered by dragging the answers and by the lists, an ordering by Alt + arrows, the move
buttons, a mouse drag and a finger on the grip; the shuffle seeded (the same seed, the same order; kept with the
progress); a question's time limit locks it at zero and counts it as unanswered, the whole quiz's ends it on the
results; the live region says the time left; reduced motion stops the countdown's animation.
"""

from __future__ import annotations

import json

import pytest

from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')
STEPS = """# Mixed

## Match the moons
- Earth -> Moon
- Mars -> Phobos
- Jupiter -> Io
> Io is volcanic.

## From the Sun outwards
1. Mercury
2. Venus
3. Earth
4. Mars
"""


def _labels(page) -> list[str]:
    return page.locator(".qz-on .qz-item .qz-label").all_inner_texts()


def _drag(page, source, target) -> None:
    start, end = source.bounding_box(), target.bounding_box()
    page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
    page.mouse.down()
    page.mouse.move(end["x"] + 20, end["y"] + end["height"] / 2, steps=10)
    page.mouse.up()


def _touch_drag(page, source, y_to: float) -> None:
    box = source.bounding_box()
    cdp = page.context.new_cdp_session(page)
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for step in range(1, 9):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove",
                                              "touchPoints": [{"x": x, "y": y + (y_to - y) * step / 8}]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def test_matching_by_drag_and_lists_and_ordering_by_keys_buttons_and_drag(tmp_path):
    index = render(tmp_path / "page", "quiz", {"quiz.md": STEPS}, "Mixed")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1000, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(READER + "window.carlegidQuizSeed = 7;")
            page.goto(index.as_uri())
            tiles = page.locator(".qz-on .qz-tile").all_inner_texts()
            assert sorted(tiles) == ["Io", "Moon", "Phobos"] and tiles != ["Moon", "Phobos", "Io"]
            assert page.locator(".qz-go").is_disabled()                       # every item needs its match
            _drag(page, page.locator(".qz-tile", has_text="Phobos"), page.locator(".qz-pair").nth(0))
            assert page.locator(".qz-pick").nth(0).input_value() == "1"       # dropped on Earth (wrong, for now)
            _drag(page, page.locator(".qz-tile", has_text="Phobos"), page.locator(".qz-pair").nth(1))
            assert page.locator(".qz-pick").nth(0).input_value() == ""        # an answer sits on one item only
            page.locator(".qz-pick").nth(0).select_option(label="Moon")
            page.locator(".qz-pick").nth(2).focus()
            page.locator(".qz-pick").nth(2).select_option(label="Io")
            page.click(".qz-go")
            assert page.locator(".qz-on .qz-result").inner_text() == "✓ That's right"
            assert page.locator(".qz-on .qz-pair.qz-right").count() == 3 and page.locator(".qz-on .qz-explain").is_visible()
            assert page.locator(".qz-pick").nth(0).is_disabled()
            page.click(".qz-go")                                              # next: the ordering, shuffled
            start = _labels(page)
            assert sorted(start) == ["Earth", "Mars", "Mercury", "Venus"] and start != ["Mercury", "Venus", "Earth", "Mars"]
            # Mercury to the top with Alt + Up
            page.locator(".qz-on .qz-item", has_text="Mercury").focus()
            for _ in range(start.index("Mercury")):
                page.keyboard.press("Alt+ArrowUp")
            assert _labels(page)[0] == "Mercury"
            assert page.evaluate("() => document.activeElement.textContent").find("Mercury") >= 0   # the focus follows
            # Venus second with its buttons
            while _labels(page).index("Venus") != 1:
                by = "Move up" if _labels(page).index("Venus") > 1 else "Move down"
                page.locator(".qz-on .qz-item", has_text="Venus").get_by_role("button", name=by).click()
            # Mars last with a mouse drag
            if _labels(page)[3] != "Mars":
                _drag(page, page.locator(".qz-on .qz-item", has_text="Mars").locator(".qz-label"),
                      page.locator(".qz-on .qz-item").nth(3))
            assert _labels(page) == ["Mercury", "Venus", "Earth", "Mars"]
            page.keyboard.press("Enter")
            assert page.locator(".qz-on .qz-result").inner_text() == "✓ That's right"
            assert page.locator(".qz-on .qz-move:not([disabled])").count() == 0
            page.click(".qz-go")
            assert page.locator(".qz-score").inner_text() == "2 of 2"
            assert errors == []
        finally:
            chrome.close()


def test_a_finger_on_the_grip_reorders_on_a_phone(tmp_path):
    index = render(tmp_path / "page", "quiz", {"quiz.md": "# T\n\n## Order\n1. a\n2. b\n3. c\n"}, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800}, has_touch=True)
            errors = watch_errors(page)
            page.add_init_script(READER + "window.carlegidQuizSeed = 3;")
            page.goto(index.as_uri())
            before = _labels(page)
            last = page.locator(".qz-on .qz-item").nth(2).bounding_box()
            _touch_drag(page, page.locator(".qz-on .qz-item").nth(0).locator(".qz-grip"), last["y"] + last["height"] - 4)
            after = _labels(page)
            assert after == before[1:] + before[:1]                           # the first item went to the end
            assert errors == []
        finally:
            chrome.close()


SHUFFLED = "# S\n\nshuffle: both\n\n" + "".join(
    f"## Question {n}\n- [x] right {n}\n- [ ] wrong {n}a\n- [ ] wrong {n}b\n- [ ] wrong {n}c\n\n" for n in range(1, 6))


def _attempt(chrome, index, seed: int, stored: str = "") -> tuple[list[str], list[str], dict]:
    page = chrome.new_page(locale="en-US")
    page.add_init_script(READER + f"window.carlegidQuizSeed = {seed};" + stored)
    page.goto(index.as_uri())
    page.wait_for_timeout(100)
    first = page.locator(".qz-on .qz-choice span").all_inner_texts()
    seen = []
    for _ in range(5):
        seen.append(page.locator(".qz-on h2").inner_text())
        page.keyboard.press("1")
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
    page.wait_for_timeout(100)
    kept = page.evaluate("() => window.__store.quiz")
    page.close()
    return seen, first, kept


def test_the_shuffle_is_seeded_and_kept_with_the_progress(tmp_path):
    index = render(tmp_path / "page", "quiz", {"quiz.md": SHUFFLED}, "S")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            one, choices_one, kept = _attempt(chrome, index, 11)
            again, choices_again, _ = _attempt(chrome, index, 11)
            other, choices_other, _ = _attempt(chrome, index, 12345)
            # a page opened again with the kept progress, whatever its own seed: the same attempt
            page = chrome.new_page(locale="en-US")
            page.add_init_script(READER + "window.carlegidQuizSeed = 999;"
                                 + "window.__store.quiz = " + json.dumps(dict(kept, done=False, at=0)) + ";")
            page.goto(index.as_uri())
            page.wait_for_function("() => document.querySelector('.qz-on h2').textContent === "
                                   + json.dumps(one[0]))
            resumed = page.locator(".qz-on .qz-choice span").all_inner_texts()
            kicker = page.locator(".qz-on .qz-kicker").inner_text()
        finally:
            chrome.close()
    assert one == again and choices_one == choices_again                   # the same seed, the same order
    assert sorted(one) == [f"Question {n}" for n in range(1, 6)]
    assert (one, choices_one) != (other, choices_other)                    # another seed, another order
    assert one != [f"Question {n}" for n in range(1, 6)] or other != [f"Question {n}" for n in range(1, 6)]
    assert kept["seed"] == 11 and sorted(kept["seq"]) == [0, 1, 2, 3, 4]
    assert resumed == choices_one and kicker.lower() == "question 1 of 5"


TIMED = "# T\n\n## First\n- [x] yes\n- [ ] no\n- [ ] maybe\ntime: 20s\n\n## Second\n- [x] a\n- [ ] b\n"


def test_a_question_s_time_runs_out_locked_and_counted_as_unanswered(tmp_path):
    index = render(tmp_path / "page", "quiz", {"quiz.md": TIMED}, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            errors = watch_errors(page)
            page.clock.install()
            page.add_init_script(READER)
            page.goto(index.as_uri())
            assert page.locator(".qz-gate").is_visible() and page.locator(".qz-step.qz-on").count() == 0
            page.keyboard.press("1")                                          # nothing before Start
            page.get_by_role("button", name="Start").click()
            assert page.locator(".qz-timer").is_visible() and page.locator(".qz-clock").inner_text() == "0:20"
            assert page.locator(".qz-sr").inner_text() == "20 seconds left"
            page.clock.run_for(10_500)
            assert page.locator(".qz-sr").inner_text() == "10 seconds left"
            page.keyboard.press("2")                                          # picked, not checked
            page.clock.run_for(5_000)
            assert page.locator(".qz-timer").get_attribute("class") == "qz-timer qz-low"     # the last quarter
            page.clock.run_for(5_000)
            assert page.locator(".qz-on .qz-result").inner_text() == "⏱ Time is up"
            assert page.locator(".qz-sr").inner_text() == "Time is up"
            assert page.locator(".qz-on .qz-choice").nth(0).is_disabled() and page.locator(".qz-on .qz-explain").is_visible()
            page.keyboard.press("Enter")                                      # on to the untimed question
            assert page.locator(".qz-timer").is_hidden()
            page.keyboard.press("1")
            page.keyboard.press("Enter")
            page.keyboard.press("Enter")
            assert page.locator(".qz-score").inner_text() == "1 of 2"
            assert page.locator(".qz-review .qz-jump").all_inner_texts() == ["First"]
            kept = page.evaluate("() => window.__store.quiz.marks[0]")
            assert kept["timeout"] is True and kept["ok"] is False
            assert errors == []
        finally:
            chrome.close()


def test_the_whole_quiz_s_time_ends_it_and_a_reload_does_not_pause_it(tmp_path):
    text = "# T\n\ntime: 1m\n\n## One\n- [x] a\n- [ ] b\n\n## Two\n- [x] a\n- [ ] b\n\n## Card\nBack\n"
    index = render(tmp_path / "page", "quiz", {"quiz.md": text}, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(locale="en-US", reduced_motion="reduce")
            page = context.new_page()
            errors = watch_errors(page)
            page.clock.install(time=1_800_000_000)
            page.add_init_script(READER)
            page.goto(index.as_uri())
            page.get_by_role("button", name="Start").click()
            assert page.locator(".qz-clock").inner_text() == "1:00"
            fuse = page.evaluate("() => getComputedStyle(document.querySelector('.qz-fuse span')).transitionDuration")
            assert fuse == "0s"                                               # reduced motion: no animation
            page.keyboard.press("1")
            page.keyboard.press("Enter")
            page.clock.run_for(30_000)
            kept, now = page.evaluate("() => [window.__store.quiz, Date.now()]")
            # opened again: the deadline is kept, the time went on
            again = context.new_page()
            again.clock.install(time=now / 1000)
            again.add_init_script(READER + "window.__store.quiz = " + json.dumps(kept) + ";")
            again.goto(index.as_uri())
            again.wait_for_function("() => !document.querySelector('.qz-timer').hidden")
            left = again.locator(".qz-clock").inner_text()
            again.clock.run_for(40_000)
            assert again.locator(".qz-done").is_visible() and again.locator(".qz-timeup").is_visible()
            assert again.locator(".qz-score").inner_text() == "1 of 3"
            assert errors == []
        finally:
            chrome.close()
    assert left in ("0:30", "0:29")
