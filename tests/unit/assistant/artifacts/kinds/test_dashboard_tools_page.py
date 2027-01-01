"""The dashboard's everyday tools (AP-3), driven in headless Chrome with real clicks, keys and taps: cross-filtering (a
bar, a slice or a point filters the other charts and the data table; the same mark again or the chip clears it; Enter
from the keyboard), the axis titles (dashboard.json, the engine's SVG, the page's redraw, the in-page editor), and every
card's Download menu (the chart as PNG, its data as CSV: quoting, CRLF, a UTF-8 BOM, the filters applied; the code
that makes them loaded on the first use)."""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.kinds import dashboard
from engine.assistant.artifacts.kinds.dashboard_svg import chart_figure
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors
from tests.unit.assistant.artifacts.kinds.page_driver import opened

playwright = pytest.importorskip("playwright.sync_api")
SPEC = {"title": "Sales", "filters": [{"type": "category", "column": "region", "label": "Region"}],
        "charts": [{"type": "kpi", "title": "Revenue", "data": "sales.csv", "y": "revenue", "agg": "sum"},
                   {"type": "bar", "title": "By region", "data": "sales.csv", "x": "region", "y": "revenue", "agg": "sum",
                    "x_title": "Region", "y_title": "Revenue (€)"},
                   {"type": "pie", "title": "Share", "data": "sales.csv", "x": "product", "y": "units", "agg": "sum"},
                   {"type": "line", "title": "Over time", "data": "sales.csv", "x": "date", "y": "revenue"}]}
CSV = ("date,region,product,revenue,units\n2026-01-05,North,\"Tea, green\",1200,10\n2026-01-20,South,=SUM(A1),800.5,7\n"
       '2026-02-03,North,"Say ""hi""",950,8\n2026-02-18,East,Tea,15000,12\n')
FILES = {"dashboard.json": json.dumps(SPEC), "sales.csv": CSV}
READY = "document.querySelectorAll('.chart-svg [data-x]').length > 0"
ROWS = "() => [...document.querySelectorAll('.data-view tbody tr')].filter((r) => !r.hidden).length"
KPI = "() => document.querySelector('[data-chart=\"0\"] .kpi-value').textContent"
DOTS = "() => document.querySelectorAll('[data-chart=\"3\"] .dot').length"


def test_the_download_code_comes_only_when_asked_and_inline_in_the_export():
    from engine.assistant.artifacts import kinds

    built = kinds.render("dashboard", FILES, "Sales")
    page = built["index.html"].decode("utf-8")
    saves = [name for name in built if name.startswith("_vendor/carlegid-dashboard-save.")]
    assert len(saves) == 1 and f'data-save="{saves[0]}"' in page
    assert b"root.CarlEgidImage = " in built[saves[0]] and "root.CarlEgidImage = " not in page   # not for a reader
    exported = kinds.export("dashboard", "html", FILES, "Sales").content.decode("utf-8")
    assert "data-save=" not in exported and "root.CarlEgidImage = " in exported       # a downloaded page has it inside


def test_axis_titles_in_the_engines_svg():
    figure = chart_figure(SPEC["charts"][1], [{"region": "North", "revenue": 3}], 1)
    assert 'viewBox="-20 0 660 340"' in figure                      # room for both titles
    assert '<text class="axis-title"' in figure and ">Region</text>" in figure and "Revenue (€)" in figure
    assert "rotate(-90" in figure
    pie = chart_figure(SPEC["charts"][2] | {"x_title": "no"}, [{"product": "Tea", "units": 3}], 2)
    assert "axis-title" not in pie                                  # a pie has no axes
    alias = chart_figure({"type": "line", "x": "a", "y": "b", "x_label": "Days"}, [{"a": 1, "b": 2}], 0)
    assert ">Days</text>" in alias


def test_cross_filtering_with_the_mouse_the_keyboard_and_the_chip(tmp_path):
    with opened(tmp_path, "dashboard", FILES, "Sales") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        assert page.locator('[data-chart="1"] .axis-title').all_text_contents() == ["Region", "Revenue (€)"]
        assert page.evaluate(KPI) == "18k" and page.evaluate(ROWS) == 4 and page.evaluate(DOTS) == 4
        page.locator('[data-chart="1"] .bar[data-x="North"]').click()
        assert page.evaluate(KPI) == "2.15k" and page.evaluate(ROWS) == 2 and page.evaluate(DOTS) == 2
        chip = page.locator(".dash-cross")
        assert chip.is_visible() and "Region: North" in chip.inner_text()
        assert page.locator('[data-chart="1"] .bar').count() == 3                 # the chart clicked keeps its bars
        assert page.locator('[data-chart="1"] .is-picked').get_attribute("data-x") == "North"
        assert page.locator('[data-chart="2"] .slice').count() == 2               # the pie: North's two products
        page.locator('[data-chart="1"] .bar[data-x="North"]').click()             # the same bar again: off
        assert page.evaluate(KPI) == "18k" and not chip.is_visible()
        page.locator('[data-chart="2"] .slice[data-x="Tea"]').click()             # a slice
        assert page.evaluate(KPI) == "15k" and page.evaluate(ROWS) == 1
        page.locator(".dash-cross-off").click()                                   # the chip's button
        assert page.evaluate(KPI) == "18k" and page.evaluate(ROWS) == 4
        page.locator('[data-chart="1"] .chart-svg').focus()                        # the keyboard
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
        page.keyboard.press("Enter")
        assert "Region: South" in chip.inner_text() and page.evaluate(ROWS) == 1
        assert page.evaluate("document.activeElement.classList.contains('chart-svg')")      # the focus stays
        assert "South" in page.locator(".dash-tip").inner_text()
        page.keyboard.press("Enter")
        assert not chip.is_visible() and page.evaluate(ROWS) == 4
        page.locator("select[aria-label=Region]").select_option(label="East")    # the dashboard's own filter too
        assert page.evaluate(ROWS) == 1 and page.evaluate(KPI) == "15k"
        assert errors == []


def test_cross_filtering_with_a_finger(tmp_path):
    with opened(tmp_path, "dashboard", FILES, "Sales", width=400, height=900, has_touch=True, is_mobile=True,
                color_scheme="dark") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.locator('[data-chart="1"] .bar[data-x="East"]').tap()
        assert page.evaluate(KPI) == "15k" and "East" in page.locator(".dash-tip").inner_text()
        assert page.locator(".dash-cross").is_visible() and errors == []


def test_the_card_menu_downloads_the_chart_as_png_and_its_data_as_csv(tmp_path):
    with opened(tmp_path, "dashboard", FILES, "Sales") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        card = page.locator('[data-chart="1"]')
        card.locator(".card-menu-button").click()
        assert card.locator(".card-menu").is_visible()
        assert page.evaluate("document.activeElement.textContent") == "Download as PNG"
        with page.expect_download() as got:
            card.get_by_role("menuitem", name="Download as PNG").click()
        picture = got.value
        assert picture.suggested_filename == "By_region.png"
        assert open(picture.path(), "rb").read(8) == b"\x89PNG\r\n\x1a\n"
        assert not card.locator(".card-menu").is_visible()
        assert page.evaluate("document.activeElement.classList.contains('card-menu-button')")
        page.locator('[data-chart="1"] .bar[data-x="North"]').click()             # filtered first
        page.locator('[data-chart="3"] .card-menu-button').focus()
        page.keyboard.press("ArrowDown")                                          # the keyboard opens it
        page.keyboard.press("ArrowDown")
        with page.expect_download() as got:
            page.keyboard.press("Enter")
        data = open(got.value.path(), "rb").read()
        assert got.value.suggested_filename == "Over_time.csv"
        assert data.startswith(b"\xef\xbb\xbf") and data.decode("utf-8-sig") == (
            "date,revenue\r\n2026-01-05,1200\r\n2026-02-03,950\r\n")
        csv = page.evaluate("CarlEgidDashboardCard.csv({index: 9, type: 'table', data: 'sales.csv'})")
        assert csv.split("\r\n")[1:] == ['2026-01-05,North,"Tea, green",1200,10', '2026-02-03,North,"Say ""hi""",950,8', ""]
        page.locator(".dash-cross-off").click()
        whole = page.evaluate("CarlEgidDashboardCard.csv({index: 9, type: 'table', data: 'sales.csv'})")
        assert "\r\n2026-01-20,South,'=SUM(A1),800.5,7\r\n" in whole              # a formula stays text
        assert '"Tea, green"' in whole and '"Say ""hi"""' in whole
        kpi = page.locator('[data-chart="0"]')
        kpi.locator(".card-menu-button").click()
        assert not kpi.get_by_role("menuitem", name="Download as PNG").is_visible()   # a KPI: its data only
        page.keyboard.press("Escape")
        assert not kpi.locator(".card-menu").is_visible() and errors == []


def test_the_editor_writes_the_axis_titles(tmp_path):
    index = render(tmp_path / "page", "dashboard", FILES, "Sales")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="it-IT", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Modifica").click()
            field = page.locator('[data-k="c3-xt"]')
            assert page.get_by_label("Titolo dell'asse X").count() >= 1
            field.fill("Giorno")
            page.locator('[data-k="c3-yt"]').fill("Ricavi")
            page.wait_for_function("document.querySelectorAll('[data-chart=\"3\"] .axis-title').length === 2")
            page.keyboard.press("Control+s")
            page.wait_for_function("window.__published.length > 0")
            sent = page.evaluate("window.__published[window.__published.length - 1]")["files"]
            assert errors == []
        finally:
            chrome.close()
    saved = json.loads(sent["dashboard.json"])
    assert saved["charts"][3]["x_title"] == "Giorno" and saved["charts"][3]["y_title"] == "Ricavi"
    assert saved["charts"][1]["x_title"] == "Region" and "x_title" not in saved["charts"][2]
    assert dashboard.validate({**FILES, **sent}) == []
