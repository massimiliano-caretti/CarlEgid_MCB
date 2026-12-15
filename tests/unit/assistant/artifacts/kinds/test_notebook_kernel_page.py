"""
The CodiCEBook page running cells (notebook_kernel.js) in a real headless Chromium, against a fake carlegid bridge
that records every call and lets the test send the kernel's events: nothing is called on open but the state (for the
owner, for a viewer, with a kernel still alive); a viewer who is not the owner gets no control; the owner's click
opens the kernel and runs the cell; streamed output reaches the screen within a frame; the result, its count and the
kernel that produced it are written into notebook.ipynb; the cut output can be saved; the runs are acknowledged after
a save; a cell whose input ran again is never run again by itself (its mark comes from the run records:
test_notebook_provenance_page.py).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.formats import ipynb

playwright = pytest.importorskip("playwright.sync_api")

READY = "performance.getEntriesByName('codicebook-all-cells').length > 0 && !!window.CodiCEBookKernel"

FAKE = r"""
(() => {
  const setup = window.__setup;
  const calls = [], listeners = [];
  const hash = (s) => { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; } return h.toString(36); };
  let n = 0;
  window.__calls = calls;
  window.__emit = (event) => listeners.forEach((fn) => fn(event));
  window.carlegid = {
    publish: (body) => { calls.push(["publish"]); return Promise.resolve({ version: 2 }); },
    capabilities: () => Promise.resolve({ role: setup.owner ? "owner" : "viewer", viewer: { is_owner: setup.owner } }),
    comments: { list: () => Promise.resolve([]), create: () => Promise.resolve({}) },
    storage: { get: () => Promise.resolve(null), set: () => Promise.resolve(null), delete: () => Promise.resolve(null) },
    kernel: {
      state: () => { calls.push(["state"]); return Promise.resolve(setup.state); },
      open: (options) => { calls.push(["open", options.language]); return Promise.resolve(setup.kernel); },
      run: (cell, code) => { calls.push(["run", cell, code]); n += 1; return Promise.resolve({ run: "r" + n, cell, code_hash: hash(code), session: "s1" }); },
      interrupt: () => { calls.push(["interrupt"]); return Promise.resolve({}); },
      close: (holder) => { calls.push(["close", holder]); return Promise.resolve({ closed: true }); },
      ack: (runs) => { calls.push(["ack", runs]); return Promise.resolve({ acknowledged: runs.length }); },
      graph: (cells) => {
        calls.push(["graph"]);
        const found = {};
        cells.forEach((cell) => {
          const defines = [], uses = [];
          cell.code.split("\n").forEach((line) => {
            const m = line.match(/^(\w+)\s*=(.*)$/);
            if (m) defines.push(m[1]);
            ((m ? m[2] : line).match(/[A-Za-z_]\w*/g) || []).forEach((w) => { if (w !== "print") uses.push(w); });
          });
          found[cell.id] = { defines, uses, parsed: true };
        });
        return Promise.resolve({ cells: found });
      },
      save: (file, name) => { calls.push(["save", file, name]); return Promise.resolve({ name }); },
      on: (fn) => listeners.push(fn),
    },
  };
})();
"""

KERNEL = {"key": "a1", "session": "s1", "alive": True, "busy": False, "closed": "", "where": "machine",
          "name": "python3", "implementation": "ipython", "implementation_version": "9.17.1", "ipykernel": "7.4.0",
          "language": "python", "language_version": "3.12.14", "python": "/env/bin/python", "folder": "/data/cb/a1",
          "network": "off", "isolated": True, "sandbox": "bubblewrap", "memory_limit_mb": 4096,
          "cell_limit_s": 7200, "idle_s": 1800, "memory_mb": 95.0, "running": "", "seq": 0, "queued": []}
OWNER = {"enabled": True, "is_owner": True, "can_run": True, "reason": "", "permission": "allowed", "kernel": None,
         "switch": {"on": True},                                  # its Run cells switch (test_notebook_switch_page.py)
         "holder": None, "limits": {"memory_mb": 4096, "cell_s": 7200, "idle_s": 1800, "budget": 1,
                                    "output_bytes": 1048576}, "folder": "/data/codicebook/a1"}


def _notebook() -> str:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [
        {"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": None, "outputs": [], "source": ["x = 2"]},
        {"cell_type": "code", "id": "c2", "metadata": {}, "execution_count": None, "outputs": [],
         "source": ["y = x * 3\n", "print(y)"]},
        {"cell_type": "markdown", "id": "c3", "metadata": {}, "source": ["A note."]},
    ]
    return ipynb.dumps(data)


def _browser(p):
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _open(p, tmp_path: Path, setup: dict):
    files = kinds.render("notebook", {"notebook.ipynb": _notebook()}, "Kernel")
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    browser = _browser(p)
    page = browser.new_page(locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(f"window.__setup = {json.dumps(setup)};" + FAKE)
    page.goto((tmp_path / "index.html").as_uri())
    page.wait_for_function(READY, timeout=20000)
    page.wait_for_timeout(400)                                # the state asked, nothing else
    return browser, page, errors


def _calls(page) -> list:
    return page.evaluate("window.__calls")


def _cell(page, index: int) -> dict:
    return page.evaluate(f"CodiCEBook.model.cell({index})")


def _done(page, run: str, cell: str, count: int, **extra) -> None:
    event = {"kind": "done", "run": run, "cell": cell, "status": "ok", "count": count, "seconds": 0.2, "total": 0}
    page.evaluate("(event) => window.__emit(event)", {**event, **extra})


def test_a_viewer_who_is_not_the_owner_never_sees_the_control(tmp_path):
    with playwright.sync_playwright() as p:
        setup = {"owner": False, "state": {"enabled": True, "is_owner": False, "can_run": False,
                                           "reason": "Only the owner runs this CodiCEBook, on the owner's own machine",
                                           "permission": "unset", "kernel": None, "holder": None}}
        browser, page, errors = _open(p, tmp_path, setup)
        try:
            assert _calls(page) == [["state"]]                                   # nothing runs on open
            assert page.locator(".nb-run").count() == 0
            assert page.locator(".nb-play").count() == 0
            assert "runs nothing" in page.locator(".nb-sub").inner_text()
            assert "Only the owner" not in page.locator(".nb-sub").inner_text()
            page.keyboard.press("Control+Enter")
            page.keyboard.press("i")
            page.keyboard.press("i")
            assert _calls(page) == [["state"]]
            assert errors == []
        finally:
            browser.close()

        setup = {"owner": True, "state": {**OWNER, "can_run": False, "enabled": False,
                                          "reason": "Running CodiCEBook cells is off on this CarlEgid"}}
        browser, page, errors = _open(p, tmp_path / "off", setup)
        try:
            assert page.locator(".nb-run").count() == 0 and page.locator(".nb-play").count() == 0
            assert "is off on this CarlEgid" in page.locator(".nb-sub").inner_text()      # said plainly to the owner
            assert _calls(page) == [["state"]] and errors == []
        finally:
            browser.close()


def test_the_owner_runs_a_cell_and_the_result_is_written_into_the_notebook(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": OWNER, "kernel": KERNEL})
        try:
            assert _calls(page) == [["state"]]                                   # nothing runs on open
            assert page.locator(".nb-play").count() == 2
            assert page.locator(".nb-kernel").get_attribute("data-state") == "off"
            assert "not a measurement" in page.locator(".nb-run-bar").inner_text()

            page.locator('.nb-cell[data-cell="c1"] .nb-play').click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'run')")
            assert [call[0] for call in _calls(page)] == ["state", "open", "run"]
            assert _calls(page)[2][1:] == ["c1", "x = 2"]
            assert "This computer" in page.locator(".nb-kernel").inner_text()           # the kernel in force, named
            page.evaluate("window.__emit({kind: 'queued', run: 'r1', cell: 'c1'})")
            page.evaluate("window.__emit({kind: 'busy', run: 'r1', cell: 'c1'})")
            took = page.evaluate("""() => new Promise((resolve) => {
                const box = document.querySelector('.nb-cell[data-cell="c1"] .nb-outputs'), start = performance.now();
                new MutationObserver(() => { if (box.textContent.includes('first line')) resolve(performance.now() - start); })
                  .observe(box, {childList: true, subtree: true, characterData: true});
                window.__emit({kind: 'stream', run: 'r1', cell: 'c1', name: 'stdout', text: 'first line\\n'});
            })""")
            assert took < 100                                                    # first byte on screen
            assert page.locator(".nb-kernel").get_attribute("data-state") == "busy"
            assert page.locator('.nb-cell[data-cell="c1"] .nb-gutter').inner_text() == "[*]"
            page.evaluate("window.__emit({kind: 'cut', run: 'r1', cell: 'c1', shown: 11, file: 'codicebook_outputs/r1.txt'})")
            _done(page, "r1", "c1", 7, total=50)
            page.wait_for_function("CodiCEBook.model.cell(0).execution_count === 7")
            cell = _cell(page, 0)
            assert cell["outputs"] == [{"output_type": "stream", "name": "stdout", "text": ["first line\n"]}]
            assert cell["metadata"]["codicebook"]["kernel"] == "machine"
            assert cell["metadata"]["codicebook"]["session"] == "s1"
            meta = json.loads(page.evaluate("CodiCEBook.model.serialize()"))["metadata"]["codicebook"]["kernel"]
            assert meta["where"] == "machine" and meta["language_version"] == "3.12.14"
            assert "Ran [7]" in page.locator('.nb-cell[data-cell="c1"] .nb-out-head').text_content()
            assert page.locator('.nb-cell[data-cell="c1"] .nb-gutter').inner_text() == "[7]"
            page.locator('.nb-cell[data-cell="c1"] .nb-cut button').click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'save')")
            assert ["save", "codicebook_outputs/r1.txt", "cell-1-output.txt"] in _calls(page)

            page.evaluate("CodiCEBook.save()")                                   # written: the engine may forget it
            page.wait_for_function("window.__calls.some((c) => c[0] === 'ack')")
            assert ["ack", ["r1"]] in _calls(page)

            page.locator('.nb-cell[data-cell="c2"] .nb-play').click()            # y = x * 3, then x again
            page.wait_for_function("window.__calls.filter((c) => c[0] === 'run').length === 2")
            _done(page, "r2", "c2", 8)
            page.locator('.nb-cell[data-cell="c1"] .nb-play').click()
            page.wait_for_function("window.__calls.filter((c) => c[0] === 'run').length === 3")
            _done(page, "r3", "c1", 9)
            page.wait_for_timeout(300)
            assert [call[0] for call in _calls(page)].count("run") == 3           # never run again by itself

            page.evaluate("window.__emit({kind: 'closed', reason: 'Closed after 30 minutes idle', session: 's1'})")
            assert page.locator(".nb-kernel").get_attribute("data-state") == "closed"
            assert "Closed after 30 minutes idle" in page.locator(".nb-kernel").inner_text()
            assert errors == []
        finally:
            browser.close()


def test_a_kernel_alive_from_an_earlier_visit_is_followed_and_nothing_runs(tmp_path):
    with playwright.sync_playwright() as p:
        state = {**OWNER, "permission": "allowed", "kernel": {**KERNEL, "busy": True}}
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": state})
        try:
            assert _calls(page) == [["state"]]
            assert page.locator(".nb-kernel").get_attribute("data-state") == "busy"
            code_hash = page.evaluate("CarlEgidKit.hash('x = 2')")
            kept = {"run": "old", "cell": "c1", "code_hash": code_hash, "status": "ok", "count": 3, "seconds": 2400.0,
                    "total": 4, "outputs": [{"output_type": "stream", "name": "stdout", "text": "done"}], "cut": None,
                    "limited": False}
            page.evaluate("(runs) => window.__emit({kind: 'resync', runs, kernel: null})", [kept])
            page.wait_for_function("CodiCEBook.model.cell(0).execution_count === 3")
            assert "Ran [3]" in page.locator('.nb-cell[data-cell="c1"] .nb-out-head').text_content()
            assert [call[0] for call in _calls(page)] == ["state"]               # what ran meanwhile, written; not run
            assert errors == []
        finally:
            browser.close()
