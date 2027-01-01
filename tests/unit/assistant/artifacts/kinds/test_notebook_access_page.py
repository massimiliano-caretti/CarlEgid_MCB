"""
The CodiCEBook page with the kernel's completion, the owner's network and read-only folder, and results the engine
wrote in (notebook_editor.js, notebook_access.js, notebook_kernel.js) in a real headless Chromium against the fake
bridge of test_notebook_kernel_page.py, extended: the cell editor offers the RUNNING kernel's names (after a dot too),
never in a string, never while no kernel runs (the words stay), and drops an answer older than the cursor; the header
says the network and the folder, the page only asks for the interface's dialogs and the disclaimer follows what is
open; a cell the engine wrote says so with its time, and a run already written in is never written twice.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.formats import ipynb
from tests.unit.assistant.artifacts.kinds.test_notebook_kernel_page import FAKE, KERNEL, OWNER, READY, _browser

playwright = pytest.importorskip("playwright.sync_api")

# the fake bridge's state follows the owner's decisions; completion answers from window.__names (a delay per prefix)
EXTEND = r"""
(() => {
  const k = window.carlegid.kernel, calls = window.__calls;
  window.__state = JSON.parse(JSON.stringify(window.__setup.state));
  window.__names = { experi: [["experiment_rate"], 0], "os.pa": [["path", "pardir"], 0], slow: [["slow_stale"], 600],
                     slowe: [["slowe_fresh"], 0] };
  k.state = () => { calls.push(["state"]); return Promise.resolve(JSON.parse(JSON.stringify(window.__state))); };
  k.complete = (code, pos) => {
    calls.push(["complete", code, pos]);
    const word = (code.slice(0, pos).match(/[\w.]*$/) || [""])[0];
    const found = window.__names[word] || [[], 0], dot = word.lastIndexOf(".");
    const start = pos - (dot >= 0 ? word.length - dot - 1 : word.length);
    return new Promise((resolve) => setTimeout(() => resolve({ matches: found[0], start, end: pos, types: [], running: true }), found[1]));
  };
  k.network = (open) => { calls.push(["network", open]); window.__state.network = open ? "allowed" : "denied"; return Promise.resolve({}); };
  k.folder = (choose) => { calls.push(["folder", choose]); window.__state.ro_folder = choose ? "/data/samples" : ""; return Promise.resolve({}); };
})();
"""


def _notebook(cells: list[dict] | None = None) -> str:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = cells or [
        {"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": None, "outputs": [], "source": ["x = 2"]},
    ]
    return ipynb.dumps(data)


def _open(p, tmp_path: Path, setup: dict, notebook: str | None = None):
    files = kinds.render("notebook", {"notebook.ipynb": notebook or _notebook()}, "Access")
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    browser = _browser(p)
    page = browser.new_page(locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(f"window.__setup = {json.dumps(setup)};" + FAKE + EXTEND)
    page.goto((tmp_path / "index.html").as_uri())
    page.wait_for_function(READY, timeout=20000)
    page.wait_for_timeout(400)
    return browser, page, errors


def _edit(page, text: str) -> None:
    """The first cell edited in CodeMirror, its text replaced by typing `text`."""
    page.evaluate("CodiCEBook.edit(0)")
    page.wait_for_selector(".nb-cm .cm-content", timeout=20000)
    page.keyboard.press("Control+a")
    page.keyboard.press("Delete")
    page.keyboard.type(text, delay=30)


def _offered(page) -> list[str]:
    page.wait_for_timeout(450)
    return page.locator(".cm-tooltip-autocomplete li").all_inner_texts()


def test_the_editor_offers_the_running_kernels_names_and_never_a_stale_answer(tmp_path):
    with playwright.sync_playwright() as p:
        state = {**OWNER, "permission": "allowed", "kernel": KERNEL}
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": state})
        try:
            _edit(page, "experi")
            assert "experiment_rate" in _offered(page)                       # the kernel's own name
            asked = [call for call in page.evaluate("window.__calls") if call[0] == "complete"]
            assert asked[-1][1:] == ["experi", 6]
            page.keyboard.press("Escape")
            _edit(page, "os.pa")
            assert "path" in _offered(page)                                  # after a dot: only the kernel knows
            page.keyboard.press("Escape")
            _edit(page, 's = "')
            page.wait_for_timeout(400)
            before = len([call for call in page.evaluate("window.__calls") if call[0] == "complete"])
            page.keyboard.type("experi", delay=30)
            page.wait_for_timeout(400)
            after = [call for call in page.evaluate("window.__calls") if call[0] == "complete"]
            assert len(after) == before                                      # never in a string
            page.keyboard.press("Escape")
            _edit(page, "slow")                                              # its answer comes after the next one
            page.wait_for_timeout(250)
            page.keyboard.type("e", delay=0)
            offered = _offered(page)
            page.wait_for_timeout(700)
            assert "slowe_fresh" in offered and "slow_stale" not in _offered(page)
            assert [call[1] for call in page.evaluate("window.__calls") if call[0] == "complete"][-2:] == ["slow", "slowe"]
            assert errors == []
        finally:
            browser.close()


def test_with_no_kernel_running_the_words_stay_and_the_kernel_is_never_asked(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": {**OWNER, "permission": "allowed"}})
        try:
            _edit(page, "experi = 1\nexpe")
            assert "experi" in _offered(page)                                # the notebook's own words
            assert not [call for call in page.evaluate("window.__calls") if call[0] in ("complete", "open")]
            assert errors == []
        finally:
            browser.close()


def test_the_header_says_the_network_and_the_folder_and_only_asks_for_the_dialogs(tmp_path):
    with playwright.sync_playwright() as p:
        state = {**OWNER, "permission": "allowed", "network": "unset", "ro_folder": ""}
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": state})
        try:
            net, folder = page.locator(".nb-access .nb-net"), page.locator(".nb-access .nb-ro")
            assert net.inner_text() == "Network off" and folder.inner_text() == "No folder to read"
            assert "no network" in page.locator(".nb-run-say").inner_text()
            assert page.locator(".nb-ro-drop").is_hidden()
            net.click()
            page.wait_for_function("document.querySelector('.nb-net').textContent === 'Network on'")
            assert ["network", True] in page.evaluate("window.__calls")
            assert "network is OPEN" in page.locator(".nb-run-say").inner_text()
            folder.click()
            page.wait_for_function("document.querySelector('.nb-ro').textContent === 'Reads samples'")
            assert ["folder", True] in page.evaluate("window.__calls")       # the page names no path
            assert "It reads /data/samples and never changes it" in page.locator(".nb-run-say").inner_text()
            net.click()                                                      # no kernel holds it: closed at once
            page.wait_for_function("document.querySelector('.nb-net').textContent === 'Network off'")
            page.locator(".nb-ro-drop").click()
            page.wait_for_function("document.querySelector('.nb-ro').textContent === 'No folder to read'")
            assert [call[:2] for call in page.evaluate("window.__calls") if call[0] in ("network", "folder")] == [
                ["network", True], ["folder", True], ["network", False], ["folder", False]]
            assert errors == []
        finally:
            browser.close()

        viewer = {"enabled": True, "is_owner": False, "can_run": False, "reason": "Only the owner runs this CodiCEBook",
                  "permission": "unset", "kernel": None, "holder": None}
        browser, page, errors = _open(p, tmp_path / "viewer", {"owner": False, "state": viewer})
        try:
            assert page.locator(".nb-access").count() == 0 and errors == []
        finally:
            browser.close()


def test_a_running_kernel_that_reads_the_folder_asks_a_second_click_and_a_change_waits_for_a_restart(tmp_path):
    with playwright.sync_playwright() as p:
        kernel = {**KERNEL, "network": "on", "ro_folder": "/data/samples"}
        state = {**OWNER, "permission": "allowed", "network": "allowed", "ro_folder": "/data/samples", "kernel": kernel}
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": state})
        try:
            net = page.locator(".nb-access .nb-net")
            assert net.inner_text() == "Network on" and page.locator(".nb-access-note").inner_text() == ""
            net.click()
            assert "Click again" in net.inner_text()
            assert not [call for call in page.evaluate("window.__calls") if call[0] == "network"]
            net.click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'network')")
            page.wait_for_function("document.querySelector('.nb-access-note').textContent !== ''")
            assert "Applies when the kernel restarts" in page.locator(".nb-access-note").inner_text()
            assert errors == []
        finally:
            browser.close()


def test_a_cell_the_engine_wrote_says_so_and_a_written_run_is_not_written_twice(tmp_path):
    mark = {"kernel": "machine", "session": "s0", "run": "old", "written_by": "engine",
            "finished_at": "2026-12-15T03:04:05+01:00"}
    cells = [{"cell_type": "code", "id": "c1", "metadata": {"codicebook": mark}, "execution_count": 4,
              "outputs": [{"output_type": "stream", "name": "stdout", "text": ["done\n"]}], "source": ["x = 2"]}]
    with playwright.sync_playwright() as p:
        state = {**OWNER, "permission": "allowed", "kernel": KERNEL}
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": state}, _notebook(cells))
        try:
            head = page.locator('.nb-cell[data-cell="c1"] .nb-out-head').text_content()
            assert "Ran on this machine [4] at" in head and "written in by CarlEgid while no page was open" in head
            assert "2026" in head
            code_hash = page.evaluate("CarlEgidKit.hash('x = 2')")
            kept = {"run": "old", "cell": "c1", "code_hash": code_hash, "status": "ok", "count": 4, "seconds": 1.0,
                    "total": 5, "outputs": [{"output_type": "stream", "name": "stdout", "text": "done\n"}],
                    "cut": None, "limited": False}
            page.evaluate("(runs) => window.__emit({kind: 'resync', runs, kernel: null})", [kept])
            page.wait_for_function("window.__calls.some((c) => c[0] === 'ack')")
            assert ["ack", ["old"]] in page.evaluate("window.__calls")
            assert page.evaluate("CodiCEBook.model.cells[0].raw") is not None    # untouched: not written again
            assert errors == []
        finally:
            browser.close()
