"""
The CodiCEBook page with the browser kernel (notebook_browser.js, notebook_kernel.js with backend "browser") in a real
headless Chromium, against a fake carlegid bridge that records every call and lets the test send the kernel's events:
  - the machine kernel off, the browser kernel on: ANY viewer gets the controls, the header names "In the browser
    (Pyodide)" and the bar says nothing runs on this computer; nothing is called on open but the state; a click opens
    the browser kernel and runs the cell; its outputs are written in, marked "browser", and labelled so; the machine
    kernel's events are not taken for its own; the network and folder controls (the machine's) are not shown;
  - both kernels possible: the header's switch names both, the machine first; it switches only while none runs;
  - the browser kernel on without the local Pyodide: said under the header, with the command;
  - the owner's provenance panel follows the browser runs with the machine kernel off;
  - a Julia notebook never offers the browser (Python only): its header names Julia and its kernel package on this
    computer, and with Julia off on this computer it runs nothing at all.
"""

from __future__ import annotations

import json

import pytest

from tests.unit.assistant.artifacts.kinds.test_notebook_kernel_page import (FAKE, KERNEL, OWNER, READY, _browser,
                                                                            _calls, _cell, _notebook)

playwright = pytest.importorskip("playwright.sync_api")

BROWSER = r"""
(() => {
  const setup = window.__setup, calls = window.__calls;
  let n = 0;
  const hash = (s) => { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; } return h.toString(36); };
  window.carlegid.kernel.browser = (op, params) => {
    calls.push(["browser", op].concat(op === "exec" ? [params.cell_id, params.code] : []));
    if (op === "open") return Promise.resolve(setup.browserKernel);
    if (op === "exec") { n += 1; return Promise.resolve({ run: "b" + n, cell: params.cell_id, code_hash: hash(params.code), session: "bS1" }); }
    if (op === "close") return Promise.resolve({ closed: true });
    return Promise.resolve({ alive: false });
  };
  window.carlegid.kernel.runs = () => { calls.push(["runs"]); return Promise.resolve({ records: [], environments: {}, cells: {} }); };
  window.carlegid.kernel.network = () => Promise.resolve({});
})();
"""

ON = {"on": True, "ready": True, "reason": "", "pyodide": "314.0.8", "python": "3.14.2", "seconds": 60,
      "memory_mb": 1024, "records": False, "packages": {"numpy": "2.4.6"}, "fetch": "python scripts/install/fetch_pyodide.py"}
VIEWER = {"enabled": False, "is_owner": False, "can_run": False, "permission": "unset", "kernel": None, "holder": None,
          "reason": "Only the owner runs this CodiCEBook, on the owner's own machine", "browser": ON,
          "switch": {"on": True}}                                 # the owner's Run cells switch: the viewer follows it
BROWSER_KERNEL = {"key": "", "session": "bS1", "alive": True, "busy": False, "where": "browser", "name": "pyodide",
                  "implementation": "Pyodide", "implementation_version": "314.0.8", "language": "python",
                  "language_version": "3.14.2", "seq": 0}


def _open(p, tmp_path, setup: dict, notebook: str = ""):
    from engine.assistant.artifacts import kinds
    for name, data in kinds.render("notebook", {"notebook.ipynb": notebook or _notebook()}, "Browser").items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    browser = _browser(p)
    page = browser.new_page(locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(f"window.__setup = {json.dumps(setup)};" + FAKE + BROWSER)
    page.goto((tmp_path / "index.html").as_uri())
    page.wait_for_function(READY, timeout=20000)
    page.wait_for_timeout(400)
    return browser, page, errors


def _emit(page, **event) -> None:
    page.evaluate("(event) => window.__emit(event)", event)


def test_a_viewer_runs_the_cells_in_the_browser_with_the_machine_kernel_off(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": False, "state": VIEWER, "browserKernel": BROWSER_KERNEL})
        try:
            assert _calls(page) == [["state"]]                                   # nothing runs on open
            assert page.locator(".nb-play").count() == 2
            pill = page.locator(".nb-kernel")
            assert pill.get_attribute("data-where") == "browser" and "In the browser (Pyodide)" in pill.inner_text()
            assert "nothing runs on this computer" in page.locator(".nb-run-bar").inner_text()
            assert "60 s" in page.locator(".nb-run-limits").inner_text()
            assert page.locator(".nb-where").count() == 0                         # only one kernel: no switch
            assert page.locator(".nb-access").count() == 0 or not page.locator(".nb-access").is_visible()

            page.locator('.nb-cell[data-cell="c1"] .nb-play').click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'browser' && c[1] === 'exec')")
            assert _calls(page) == [["state"], ["browser", "open"], ["browser", "exec", "c1", "x = 2"]]
            assert page.locator(".nb-kernel").get_attribute("data-state") == "idle"
            _emit(page, kind="closed", reason="the machine's", session="s1")       # not the kernel in force
            assert page.locator(".nb-kernel").get_attribute("data-state") == "idle"
            _emit(page, kind="queued", run="b1", cell="c1", backend="browser",
                  code_hash=page.evaluate("CarlEgidKit.hash('x = 2')"))
            _emit(page, kind="busy", run="b1", cell="c1", backend="browser")
            _emit(page, kind="output", run="b1", cell="c1", backend="browser",
                  output={"output_type": "execute_result", "execution_count": 1, "metadata": {},
                          "data": {"text/plain": "2", "text/html": "<b>two</b>"}})
            _emit(page, kind="done", run="b1", cell="c1", backend="browser", status="ok", count=1, seconds=0.05, total=0)
            page.wait_for_function("CodiCEBook.model.cell(0).execution_count === 1")
            cell = _cell(page, 0)
            assert cell["metadata"]["codicebook"] == {"kernel": "browser", "session": "bS1", "run": "b1"}
            assert cell["outputs"][0]["data"]["text/html"] in ("<b>two</b>", ["<b>two</b>"])
            meta = json.loads(page.evaluate("CodiCEBook.model.serialize()"))["metadata"]["codicebook"]["kernel"]
            assert meta["where"] == "browser" and meta["pyodide"] == "314.0.8" and meta["language_version"] == "3.14.2"
            head = page.locator('.nb-cell[data-cell="c1"] .nb-out-head').text_content()
            assert "Ran [1]" in head and "in the browser" in head
            assert page.locator('.nb-cell[data-cell="c1"] .nb-output b').inner_text() == "two"

            _emit(page, kind="closed", reason="Stopped: the browser kernel was ended, its variables are lost",
                  session="bS1", backend="browser")
            assert page.locator(".nb-kernel").get_attribute("data-state") == "closed"
            assert "variables are lost" in page.locator(".nb-kernel").inner_text()
            assert errors == []
        finally:
            browser.close()


def test_the_switch_names_both_kernels_and_changes_only_while_none_runs(tmp_path):
    with playwright.sync_playwright() as p:
        state = {**OWNER, "permission": "allowed", "browser": {**ON, "records": True}}
        setup = {"owner": True, "state": state, "kernel": KERNEL, "browserKernel": BROWSER_KERNEL}
        browser, page, errors = _open(p, tmp_path, setup)
        try:
            switch = page.locator(".nb-where button")
            assert switch.all_inner_texts() == ["This computer", "In the browser (Pyodide)"]
            assert switch.nth(0).get_attribute("aria-pressed") == "true"
            assert "This computer" in page.locator(".nb-kernel").inner_text()
            switch.nth(1).click()
            assert switch.nth(1).get_attribute("aria-pressed") == "true"
            assert "In the browser (Pyodide)" in page.locator(".nb-kernel").inner_text()
            assert not page.locator(".nb-access").is_visible()                    # the machine's network, folder
            page.locator('.nb-cell[data-cell="c1"] .nb-play').click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'browser' && c[1] === 'exec')")
            assert ["open", "machine"] not in _calls(page) and not [c for c in _calls(page) if c[0] == "open"]
            assert switch.nth(0).is_disabled()                                    # a kernel runs: no switching
            page.evaluate("CodiCEBookKernel.use('machine')")
            assert "In the browser (Pyodide)" in page.locator(".nb-kernel").inner_text()
            assert errors == []
        finally:
            browser.close()


def test_a_missing_copy_is_said_and_the_owners_provenance_follows_the_browser(tmp_path):
    with playwright.sync_playwright() as p:
        missing = {**VIEWER, "browser": {**ON, "ready": False,
                                         "reason": "Python in the browser needs the local copy of Pyodide, which is not "
                                                   "on this computer yet: python scripts/install/fetch_pyodide.py"}}
        browser, page, errors = _open(p, tmp_path, {"owner": False, "state": missing})
        try:
            note = page.locator(".nb-missing")
            assert "fetch_pyodide.py" in note.inner_text() and note.get_attribute("role") == "note"
            assert page.locator(".nb-play").count() == 0 and _calls(page) == [["state"]]
            assert errors == []
        finally:
            browser.close()

        off = {**OWNER, "enabled": False, "can_run": False, "reason": "Running CodiCEBook cells is off on this CarlEgid",
               "browser": {**ON, "records": True}}
        browser, page, errors = _open(p, tmp_path / "owner", {"owner": True, "state": off})
        try:
            page.wait_for_function("window.__calls.some((c) => c[0] === 'runs')")
            assert page.locator(".nb.has-provenance").count() == 1
            assert "In the browser (Pyodide)" in page.locator(".nb-kernel").inner_text()
            assert errors == []
        finally:
            browser.close()


def _julia() -> str:
    from engine.formats import ipynb
    data = json.loads(ipynb.blank("julia"))
    data["cells"] = [{"cell_type": "code", "id": "j1", "metadata": {}, "execution_count": None, "outputs": [],
                      "source": ["x = 2"]}]
    return ipynb.dumps(data)


def test_a_julia_notebook_names_its_kernel_and_never_offers_the_browser(tmp_path):
    julia = {**KERNEL, "name": "julia-1.12", "implementation": "julia", "language": "julia",
             "language_version": "1.12.1", "kernel_package": "IJulia 1.34.5"}
    with playwright.sync_playwright() as p:
        state = {**OWNER, "permission": "allowed", "kernel": julia, "languages": {"julia": ""}, "browser": ON}
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": state}, _julia())
        try:
            assert page.locator(".nb-where button").count() == 0                  # Python only in the browser
            head = page.locator(".nb-kernel").inner_text()
            assert "Julia 1.12.1 · IJulia 1.34.5" in head and "This computer" in head
            assert page.locator(".nb-kernel").get_attribute("data-where") == "machine"
            assert errors == []
        finally:
            browser.close()

        off = {**OWNER, "languages": {"julia": "Julia cells are off on this CarlEgid"}, "browser": ON}
        browser, page, errors = _open(p, tmp_path / "off", {"owner": True, "state": off}, _julia())
        try:
            assert page.locator(".nb-play").count() == 0 and page.locator(".nb-where button").count() == 0
            assert "Julia cells are off" in page.locator(".nb-sub").inner_text()
            assert not [call for call in _calls(page) if call[0] in ("open", "exec", "browser")] and errors == []
        finally:
            browser.close()
