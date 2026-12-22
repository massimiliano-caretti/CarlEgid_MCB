"""
A dashboard chart's type changed from its own card while editing (assets/dashboard_edit.js quickTypes), as a chart's
quick menu in Google Sheets: bars, line, area, pie and table buttons on every chart card (none on a KPI, none for a
reader or out of editing), drawn again at once, one undo step, saved through the editor's path as dashboard.json;
keyboard reachable, readable in the dark, and on a phone.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.examples import source
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")
READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


def _contrast(page, locator) -> float:
    return locator.evaluate("""n => {
      const rgb = (c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number);
      const lum = (c) => { const v = rgb(c).map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); });
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
      const s = getComputedStyle(n), a = lum(s.color), b = lum(s.backgroundColor);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }""")


def test_a_chart_type_changes_from_its_card(tmp_path):
    files = dict(source("home_budget"))
    charts = json.loads(files["dashboard.json"])["charts"]
    first = next(at for at, chart in enumerate(charts) if chart["type"] not in ("kpi", "table", "pie"))
    index = render(tmp_path / "page", "dashboard", files, "Household budget")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            reader = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            reader.add_init_script(READER)
            reader.goto(index.as_uri())
            reader.wait_for_timeout(300)
            assert reader.locator(".de-types").count() == 0                    # a reader: no buttons, no editor
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").click()
            card = page.locator(f'main.dashboard figure[data-chart="{first}"]')
            group = card.locator(".de-types")
            assert group.is_visible() and group.get_attribute("aria-label") == "Chart type"
            assert page.locator("main.dashboard figure.kpi .de-types").count() == 0
            assert group.locator(f'[data-type="{charts[first]["type"]}"]').get_attribute("aria-pressed") == "true"
            group.locator('[data-type="line"]').click()
            card = page.locator(f'main.dashboard figure[data-chart="{first}"]')
            page.wait_for_function(f"document.querySelector('main.dashboard figure[data-chart=\"{first}\"] .chart-svg path.line, "
                                   f"main.dashboard figure[data-chart=\"{first}\"] .chart-svg polyline') !== null", timeout=3000)
            assert card.locator('[data-type="line"]').get_attribute("aria-pressed") == "true"
            assert page.evaluate("document.activeElement.getAttribute('data-type')") == "line"       # the focus kept
            assert page.locator(f'[data-k="c{first}-type"]').input_value() == "line"                # the panel follows
            page.keyboard.press("Tab")                                         # line -> area -> pie, Enter
            page.keyboard.press("Tab")
            page.keyboard.press("Enter")
            assert card.locator('[data-type="pie"]').get_attribute("aria-pressed") == "true"
            pressed = card.locator('[aria-pressed="true"]')
            assert _contrast(page, pressed) >= 4.5
            page.keyboard.press("Control+z")                                   # one undo step
            assert card.locator('[data-type="line"]').get_attribute("aria-pressed") == "true"
            page.keyboard.press("Control+s")
            page.wait_for_function("window.__published.length > 0")
            sent = json.loads(page.evaluate("window.__published.at(-1).files['dashboard.json']"))
            assert sent["charts"][first]["type"] == "line"
            assert [c["type"] for at, c in enumerate(sent["charts"]) if at != first] == \
                [c["type"] for at, c in enumerate(charts) if at != first]
            page.get_by_role("button", name="Done").click()
            assert not page.locator(".de-types").first.is_visible()            # out of editing: gone
            assert errors == []
        finally:
            chrome.close()


def test_chart_type_buttons_on_a_phone_in_the_dark(tmp_path):
    index = render(tmp_path / "page", "dashboard", dict(source("home_budget")), "Household budget")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="it-IT", viewport={"width": 390, "height": 800}, has_touch=True,
                                   color_scheme="dark")
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.locator(".ce-edit-btn").tap()
            group = page.locator("main.dashboard .de-types").first
            group.scroll_into_view_if_needed()
            box = group.bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= 390
            assert group.get_attribute("aria-label") == "Tipo di grafico"
            group.locator('[data-type="table"]').tap()
            assert group.locator('[data-type="table"]').get_attribute("aria-pressed") == "true" or \
                page.locator('main.dashboard .de-types').first.locator('[data-type="table"]').get_attribute("aria-pressed") == "true"
            pressed = page.locator('main.dashboard .de-types').first.locator('[aria-pressed="true"]')
            assert _contrast(page, pressed) >= 4.5
            idle = page.locator('main.dashboard .de-types').first.locator('[aria-pressed="false"]').first
            assert idle.evaluate("n => getComputedStyle(n).color") != "rgb(0, 0, 0)"
            assert errors == []
        finally:
            chrome.close()
