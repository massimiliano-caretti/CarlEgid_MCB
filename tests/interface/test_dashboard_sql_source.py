"""
A dashboard over a SQL connector (ART-Q, 2026-12-01): DuckDB, MySQL, PostgreSQL... answer {columns, rows} with each row
a list (engine/integrations/connectors/drivers.py rows_of). Before the fix the page turned every row into {value:
[...]}, so no chart could name a column and the dashboard stayed empty ("No data yet" on a live connector). The page
of the dashboard kind is opened in headless Chromium (skipped without a browser) with a stub bridge answering as the
connector does: the chart is drawn from the named columns, a list of objects still works, and Refresh shows the new
answer.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from tests.interface.test_app_shell import _browser
from tests.support.kind_pages import whole

playwright = pytest.importorskip("playwright.sync_api")

URL = "http://dashboard.test/"
SPEC = {"title": "Sales", "sources": [{"id": "s", "connector": "duckdb", "operation": "query",
                                       "args": {"sql": "SELECT month, sales FROM sales"}}],
        "charts": [{"type": "bar", "title": "Sales", "source": "s", "x": "month", "y": "sales"}]}
# The bridge as the dashboard sees it: a db without a cache, a viewer who is not the owner, the connector's answers
STUB = """window.__answers = %s; window.__calls = 0;
window.carlegid = { db: { get: async () => null, list: async () => [], set: async () => ({}) },
  connectors: { call: async () => ({ data: window.__answers[Math.min(window.__calls++, window.__answers.length - 1)] }) },
  capabilities: async () => ({ viewer: { is_owner: false } }), notify: () => true };"""
LABELS = "() => [...document.querySelectorAll('[data-chart] svg text')].map((node) => node.textContent)"
TABLE = {"columns": ["month", "sales"], "rows": [["Jan", 10], ["Feb", 20], ["Mar", 75]], "truncated": False}


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        opened = _browser(p)
        yield opened
        opened.close()


def _open(browser, answers: list):
    html = whole(kinds.render("dashboard", {"dashboard.json": json.dumps(SPEC).encode()}))     # served alone: inline
    page = browser.new_page()
    page.add_init_script(STUB % json.dumps(answers))
    page.route(URL, lambda route: route.fulfill(status=200, body=html, content_type="text/html"))
    page.goto(URL, wait_until="load")
    page.wait_for_function("window.__calls > 0")
    page.wait_for_timeout(300)
    return page


def test_a_sql_answer_is_charted_by_its_column_names(browser):
    page = _open(browser, [TABLE])
    labels = page.evaluate(LABELS)
    assert {"Jan", "Feb", "Mar"} <= set(labels) and "80" in labels          # the categories and a tick above 75
    assert "No data yet" not in page.inner_text("main")
    page.close()


def test_a_list_of_objects_still_works_and_refresh_shows_the_new_answer(browser):
    newer = {"columns": ["month", "sales"], "rows": [["Jan", 10], ["Feb", 20], ["Mar", 75], ["Apr", 140]]}
    page = _open(browser, [[{"month": "Jan", "sales": 10}, {"month": "Feb", "sales": 20}], newer])
    assert {"Jan", "Feb"} <= set(page.evaluate(LABELS)) and "Apr" not in page.evaluate(LABELS)
    page.click(".dash-refresh")
    page.wait_for_function("window.__calls > 1")
    page.wait_for_timeout(300)
    labels = page.evaluate(LABELS)
    assert {"Jan", "Feb", "Mar", "Apr"} <= set(labels) and "150" in labels       # ticks up to 150
    page.close()
