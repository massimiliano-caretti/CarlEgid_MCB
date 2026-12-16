"""The dashboard page driven with real clicks, keys and taps: the data table follows the dashboard's filters, its
numbers are written in the page's language with the series' unit and right-aligned, its search box shows what it is
for, the grid leaves no hole, and a chart's tooltips answer a mouse, a finger and the keyboard."""

from __future__ import annotations

import json

from tests.unit.assistant.artifacts.kinds.page_driver import opened

SPEC = {"title": "Sales", "filters": [{"type": "date", "column": "date", "label": "Period"},
                                      {"type": "category", "column": "region", "label": "Region"}],
        "charts": [{"type": "kpi", "title": "Revenue", "data": "sales.csv", "y": "revenue", "agg": "sum", "unit": "€"},
                   {"type": "bar", "title": "By region", "data": "sales.csv", "x": "region", "y": "revenue", "agg": "sum"},
                   {"type": "line", "title": "Over time", "data": "sales.csv", "x": "date", "y": "revenue"},
                   {"type": "bar", "title": "Units", "data": "sales.csv", "x": "region", "y": "units", "agg": "sum"},
                   {"type": "area", "title": "Area", "data": "sales.csv", "x": "date", "y": "units"},
                   {"type": "scatter", "title": "Units vs revenue", "data": "sales.csv", "x": "units", "y": "revenue"}]}
CSV = """date,region,product,revenue,units,year
2026-01-05,North,A,1200,10,2026
2026-01-20,South,B,800.5,7,2026
2026-02-03,North,B,950,8,2026
2026-02-18,East,A,15000,12,2026
"""
FILES = {"dashboard.json": json.dumps(SPEC), "sales.csv": CSV}
READY = "document.querySelector('.chart-svg') && document.querySelector('.data-count').textContent"
ROWS = "() => [...document.querySelectorAll('.data-view tbody tr')].filter((r) => !r.hidden).map((r) => [...r.cells].map((c) => c.textContent))"


def test_the_data_table_follows_the_filters_and_writes_numbers_in_the_language(tmp_path):
    with opened(tmp_path, "dashboard", FILES, "Sales", locale="it-IT") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        rows = page.evaluate(ROWS)
        assert rows[1] == ["2026-01-20", "South", "B", "800,50 €", "7", "2026"]       # decimals, unit, no 2.026
        assert rows[3][3] == "15.000,00 €"
        assert page.locator(".data-view td.num").first.evaluate("n => getComputedStyle(n).textAlign") == "right"
        assert page.locator(".data-filter").get_attribute("placeholder") == "Filtra righe…"
        page.locator("select[aria-label=Region]").select_option(label="North")
        assert [row[1] for row in page.evaluate(ROWS)] == ["North", "North"]
        assert page.locator(".data-count").inner_text() == "2 di 4 righe"
        page.locator("input[aria-label='Period · Da']").fill("2026-02-01")
        page.locator("input[aria-label='Period · Da']").dispatch_event("change")
        assert [row[0] for row in page.evaluate(ROWS)] == ["2026-02-03"]
        page.locator(".data-filter").fill("zzz")
        assert page.evaluate(ROWS) == []
        page.locator(".data-filter").fill("")
        page.get_by_role("button", name="Azzera i filtri").click()
        assert len(page.evaluate(ROWS)) == 4
        page.locator(".chart-data summary").first.click()                    # a chart's own data table too
        cells = page.locator(".chart-data").first.locator("td.num").all_text_contents()
        assert "15.000,0" in cells and errors == []                          # its decimals, grouped


def test_the_grid_has_no_hole_and_tooltips_answer_mouse_touch_and_keys(tmp_path):
    with opened(tmp_path, "dashboard", FILES, "Sales", width=1280) as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        boxes = page.evaluate("""() => { const g = document.querySelector('.grid').getBoundingClientRect();
          return [...document.querySelectorAll('.grid > .card')].map((c) => { const b = c.getBoundingClientRect();
            return [Math.round(b.top), Math.round(b.right - g.right)]; }); }""")
        last_top = max(top for top, _ in boxes)
        assert any(top == last_top and abs(gap) <= 1 for top, gap in boxes)       # the last row reaches the edge
        bar = page.locator(".chart-svg .bar").first
        bar.hover()
        tip = page.locator(".dash-tip")
        assert tip.is_visible() and "North" in tip.inner_text()
        assert page.locator(".chart-svg").first.locator("title").count() == 0      # no second, native tooltip
        page.mouse.move(5, 5)
        page.locator(".chart-svg").first.focus()
        page.keyboard.press("ArrowRight")
        assert tip.is_visible() and tip.inner_text()
        first = tip.inner_text()
        page.keyboard.press("ArrowRight")
        assert tip.inner_text() != first
        page.keyboard.press("Escape")
        assert not tip.is_visible() and errors == []
    with opened(tmp_path / "touch", "dashboard", FILES, "Sales", width=400, height=800, has_touch=True,
                is_mobile=True) as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.locator(".chart-svg .bar").first.tap()
        tip = page.locator(".dash-tip")
        assert tip.is_visible() and "North" in tip.inner_text()
        page.locator("h1").tap()
        assert not tip.is_visible() and errors == []
