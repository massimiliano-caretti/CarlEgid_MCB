"""
The results inbox says how a run really ended (run_outcome.py, kept in the item's payload): a run that answered with its
tests failing is not shown as "completed", and "Verified" is written only when its tests or checks passed. On the real
module in headless Chromium.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

SCRIPT = """
async (items) => {
  const { statusText } = await import("/js/components/results_inbox.js");
  return items.map((item) => statusText(item));
}
"""


def _item(status: str, outcome: str | None = None, why: str = "") -> dict:
    return {"status": status, "payload": {"outcome": {"status": outcome, "why": why}} if outcome else {}}


CASES = [
    (_item("completed", "partial", "tests fail"), "Partial result: the tests fail"),
    (_item("completed", "partial", "the work did not finish"), "Partial result: the work did not finish"),
    (_item("completed", "partial", "the requested result is partial"), "Partial result: a requested part is missing"),
    (_item("completed", "partial", "recipe not_run: no pytest here"), "Partial result: its checks could not run"),
    (_item("completed", "partial", "something new"), "Partial result: something new"),
    (_item("completed", "verified", "tests passed"), "Verified"),
    (_item("completed", "done"), "completed"),
    (_item("completed"), "completed"),
    ({"status": "completed"}, "completed"),
    (_item("failed", "error", "the run gave no answer"), "failed"),
    (_item("draft"), "draft"),
]


def test_the_inbox_says_how_a_run_really_ended():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            shown = page.evaluate(SCRIPT, [item for item, _ in CASES])
            browser.close()
    finally:
        server.shutdown()
    assert shown == [text for _, text in CASES]


def test_the_reasons_are_the_ones_the_engine_writes():
    """A reason reworded in the engine would silently fall back to English: both files keep the same words."""
    engine = (INTERFACE.parent / "engine" / "assistant" / "scheduler" / "run_outcome.py").read_text(encoding="utf-8")
    for reason in ("tests fail", "the work did not finish", "the requested result is partial"):
        assert f'return PARTIAL, "{reason}"' in engine
    assert '"not_run": PARTIAL' in engine and 'f"recipe {self.recipe}"' in engine
