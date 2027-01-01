"""
The CodiCEBook's "Run cells" switch (notebook_switch.js, notebook_kernel.js) in a real headless Chromium, against a
fake carlegid bridge (with a stand-in kernel host) that records every call:
  - off (the default): the owner sees the switch off in the header; Run, Run all and the run keys are disabled with a
    hint pointing at it, the bar says nothing is loaded, and the page makes no call but the state: no kernel open, no
    browser kernel, no warm-up;
  - switched on: one switch call, then a click runs the cell as before (open, then the run);
  - switched off while a cell runs: one switch call, the kernel shown closed with its variables lost, the running cell
    ended, Run disabled again and nothing more sent; the browser kernel is closed the same way;
  - the master switches: with no way to run here (interface.notebook_kernel off and no browser kernel, or Julia off)
    the switch is drawn disabled with the reason naming the setting; with only the browser kernel, it can be turned on;
  - a viewer who is not the owner never gets the switch, and gets the browser kernel only while the owner's is on.
"""

from __future__ import annotations

import json

import pytest

from tests.unit.assistant.artifacts.kinds.test_notebook_browser_page import BROWSER, BROWSER_KERNEL, ON, VIEWER, _julia
from tests.unit.assistant.artifacts.kinds.test_notebook_kernel_page import (FAKE, KERNEL, OWNER, READY, _browser,
                                                                            _calls, _notebook)

playwright = pytest.importorskip("playwright.sync_api")

SWITCH = r"""
(() => {
  const calls = window.__calls;
  window.carlegid.kernel.switch = (on, language) => {
    calls.push(["switch", on, language]);
    return Promise.resolve({ capability: "kernel", state: on ? "allowed" : "denied", on: on });
  };
})();
"""
OFF = {**OWNER, "can_run": False, "permission": "unset", "switch": {"on": False}}
KERNEL_OFF = "Running CodiCEBook cells is off on this CarlEgid (Settings: interface.notebook_kernel)"


def _open(p, tmp_path, setup: dict, notebook: str = ""):
    from engine.assistant.artifacts import kinds
    for name, data in kinds.render("notebook", {"notebook.ipynb": notebook or _notebook()}, "Switch").items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    browser = _browser(p)
    page = browser.new_page(locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(f"window.__setup = {json.dumps(setup)};" + FAKE + BROWSER + SWITCH)
    page.goto((tmp_path / "index.html").as_uri())
    page.wait_for_function(READY, timeout=20000)
    page.wait_for_timeout(400)
    return browser, page, errors


def _acts(page) -> list:
    """The calls but the run records' reads (notebook_provenance.js reads them on open: nothing runs or loads)."""
    return [call for call in _calls(page) if call[0] not in ("runs", "graph")]


def _kinds(page) -> list:
    return [call[0] for call in _acts(page)]


def test_off_by_default_nothing_is_loaded_then_on_runs_and_off_ends_the_running_kernel(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": OFF, "kernel": KERNEL})
        try:
            switch = page.locator(".nb-switch")
            assert switch.get_attribute("role") == "switch" and switch.get_attribute("aria-checked") == "false"
            assert "Run cells" in switch.text_content() and "Off" in switch.text_content() and switch.is_enabled()
            plays = page.locator(".nb-play")
            assert plays.count() == 2 and plays.nth(0).is_disabled()
            assert plays.nth(0).get_attribute("title") == "Turn on Run cells in the header first"
            assert page.locator('[data-kernel="all"]').is_disabled()
            assert "nothing is loaded" in page.locator(".nb-run-say").inner_text()
            assert page.locator(".nb-run-limits").is_hidden()
            page.evaluate("CodiCEBook.select(0)")
            page.keyboard.press("Control+Enter")
            page.keyboard.press("Shift+Enter")
            page.wait_for_timeout(200)
            assert "Turn on Run cells" in page.locator(".nb-toast").inner_text()
            assert _acts(page) == [["state"]]                        # no open, no browser kernel, no warm-up

            switch.click()
            page.wait_for_function("document.querySelector('.nb-switch').getAttribute('aria-checked') === 'true'")
            assert _acts(page)[1] == ["switch", True, "python"] and plays.nth(0).is_enabled()
            assert page.locator(".nb-run-limits").is_visible() and "not a measurement" in page.locator(".nb-run-say").inner_text()
            plays.nth(0).click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'run')")
            assert _kinds(page) == ["state", "switch", "state", "open", "run"]     # the state again: its limits
            page.evaluate("window.__emit({kind: 'queued', run: 'r1', cell: 'c1', code_hash: CarlEgidKit.hash('x = 2')})")
            page.evaluate("window.__emit({kind: 'busy', run: 'r1', cell: 'c1'})")
            assert page.locator(".nb-kernel").get_attribute("data-state") == "busy"

            switch.click()                                            # off while the cell runs
            page.wait_for_function("document.querySelector('.nb-switch').getAttribute('aria-checked') === 'false'")
            assert _acts(page)[-1] == ["switch", False, "python"]
            pill = page.locator(".nb-kernel")
            assert pill.get_attribute("data-state") == "closed" and "variables are lost" in pill.inner_text()
            assert page.locator('.nb-cell[data-cell="c1"] .nb-gutter').inner_text() != "[*]"   # the run ended
            assert plays.nth(0).is_disabled() and plays.nth(1).is_disabled()
            before = len(_acts(page))
            page.evaluate("CodiCEBook.select(1)")
            page.keyboard.press("Control+Enter")
            page.wait_for_timeout(200)
            assert len(_acts(page)) == before                         # nothing more sent
            assert errors == []
        finally:
            browser.close()


def test_the_browser_kernel_is_closed_when_switched_off_and_a_viewer_follows_the_owners_switch(tmp_path):
    machine_off = {**OWNER, "enabled": False, "can_run": False, "reason": KERNEL_OFF, "browser": ON}
    with playwright.sync_playwright() as p:
        setup = {"owner": True, "state": {**machine_off, "switch": {"on": False}}, "browserKernel": BROWSER_KERNEL}
        browser, page, errors = _open(p, tmp_path, setup)
        try:
            switch = page.locator(".nb-switch")
            assert switch.is_enabled() and switch.get_attribute("aria-checked") == "false"   # the browser alone
            assert _acts(page) == [["state"]]
            switch.click()
            page.wait_for_function("document.querySelector('.nb-switch').getAttribute('aria-checked') === 'true'")
            page.locator('.nb-cell[data-cell="c1"] .nb-play').click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'browser' && c[1] === 'exec')")
            switch.click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'browser' && c[1] === 'close')")
            assert ["switch", False, "python"] in _calls(page)
            assert "variables are lost" in page.locator(".nb-kernel").inner_text()
            assert errors == []
        finally:
            browser.close()

        for on, plays in ((False, 0), (True, 2)):
            state = {**VIEWER, "switch": {"on": on}}
            browser, page, errors = _open(p, tmp_path / f"viewer{on}", {"owner": False, "state": state,
                                                                       "browserKernel": BROWSER_KERNEL})
            try:
                assert page.locator(".nb-switch").count() == 0 or page.locator(".nb-switch").is_hidden()
                assert page.locator(".nb-play").count() == plays and _acts(page) == [["state"]]
                assert errors == []
            finally:
                browser.close()


def test_the_master_switches_keep_it_disabled_with_the_setting_named(tmp_path):
    with playwright.sync_playwright() as p:
        state = {**OFF, "enabled": False, "reason": KERNEL_OFF,
                 "browser": {"on": False, "ready": False, "reason": "off (Settings: interface.notebook_browser_kernel)"}}
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": state})
        try:
            switch = page.locator(".nb-switch")
            assert switch.is_disabled() and "interface.notebook_kernel" in switch.get_attribute("title")
            assert "interface.notebook_kernel" in page.locator(".nb-sub").inner_text()
            assert page.locator(".nb-play").count() == 0 and _acts(page) == [["state"]] and errors == []
        finally:
            browser.close()

        julia_off = "Running Julia and R CodiCEBook cells is off on this CarlEgid (Settings: interface.notebook_julia_r)"
        state = {**OFF, "languages": {"julia": julia_off}, "browser": ON}
        browser, page, errors = _open(p, tmp_path / "julia", {"owner": True, "state": state}, _julia())
        try:
            switch = page.locator(".nb-switch")
            assert switch.is_disabled() and "interface.notebook_julia_r" in switch.get_attribute("title")
            assert _acts(page) == [["state"]] and errors == []
        finally:
            browser.close()
