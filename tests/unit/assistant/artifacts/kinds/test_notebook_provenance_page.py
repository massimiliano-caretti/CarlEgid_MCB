"""
Provenance in a CodiCEBook page (notebook_provenance.js) in a real headless Chromium, against the fake bridge of
test_notebook_kernel_page.py extended with carlegid.kernel.runs / .redo:
  - opening reads the records and runs nothing; the stale marks come from the RECORDED graph (the run that last
    defined each name, in the order the kernel ran them) against the code now: "changed after this ran" fades the
    outputs, "ran again after this ran" is only said;
  - "Where this came from" shows the run, the files with their hashes, the kernel and the environment; outputs no run
    recorded are "stored in the file", never checked;
  - "Run what depends on this" and "Redo this" first SAY what would run (cells, time, the environment that differs,
    the inputs that changed); Cancel runs nothing, only "Run them" runs, each cell through the kernel's own run;
  - a viewer who is not the owner gets none of it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.formats import ipynb
from engine.tools.code.notebook_kernel import code_hash
from tests.unit.assistant.artifacts.kinds.test_notebook_kernel_page import FAKE, KERNEL, OWNER, READY, _browser

playwright = pytest.importorskip("playwright.sync_api")

RECORDS = r"""
(() => {
  const g = window.carlegid, calls = window.__calls;
  g.kernel.runs = (run) => { calls.push(["runs", run || ""]); return Promise.resolve(run ? window.__detail : window.__records); };
  g.kernel.redo = (run) => { calls.push(["redo", run]); return Promise.resolve(window.__redo); };
})();
"""
X, Y = "x = 2", "y = x * 3\nprint(y)"


def _notebook() -> str:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [
        {"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": None, "outputs": [], "source": [X]},
        {"cell_type": "code", "id": "c2", "metadata": {"codicebook": {"kernel": "machine", "session": "s1", "run": "r2"}},
         "execution_count": 2, "source": ["y = x * 3\n", "print(y)"],
         "outputs": [{"output_type": "stream", "name": "stdout", "text": ["6\n"]}]},
        {"cell_type": "markdown", "id": "c3", "metadata": {}, "source": ["A note."]},
        {"cell_type": "code", "id": "c4", "metadata": {}, "execution_count": 7, "source": ["print('old')"],
         "outputs": [{"output_type": "stream", "name": "stdout", "text": ["from somewhere else\n"]}]},
    ]
    return ipynb.dumps(data)


def _record(run: str, cell: str, code: str, depends: list | None = None, seconds: float = 0.5) -> dict:
    return {"run": run, "cell": cell, "code_hash": code_hash(code), "status": "ok", "error": "", "started": 1.0,
            "finished": 1.5, "seconds": seconds, "count": 1, "session": "s1", "environment": "env1",
            "depends": depends or [], "files_known": True, "inputs": 1, "written": 0, "outputs": 1,
            "same_as_before": None}


def _records(first_code: str, again: bool) -> dict:
    found = [_record("r1", "c1", first_code), _record("r2", "c2", Y, [{"name": "x", "run": "r1", "cell": "c1",
                                                                         "code_hash": code_hash(first_code)}])]
    if again:
        found.append(_record("r3", "c1", first_code))
    return {"records": found, "environments": {"env1": {"id": "env1", "python": "3.12.14", "packages": 2}},
            "cells": {"c2": {"run": "r2", "recorded": True, "matches": True},
                      "c4": {"run": "", "recorded": False, "matches": None}},
            "limit": 200, "environment_now": "env2"}


DETAIL = {"record": {"run": "r2", "code_sha256": "ab" * 32, "files_known": True,
                     "inputs": [{"path": "data.csv", "root": "folder", "sha256": "cd" * 32, "bytes": 2048}],
                     "written": [], "kernel": {"python": "3.12.14", "implementation_version": "9.1", "ipykernel": "7.0"},
                     "backend": {"sandbox": "bubblewrap", "network": "off", "gpu": False}},
          "environment": {"id": "env1", "python": "3.12.14", "packages": {"numpy": "1.26.4", "pandas": "2.2.0"}}}
REDO = {"run": "r2", "steps": [{"run": "r1", "cell": "c1", "code_hash": code_hash(X), "seconds": 0.5},
                               {"run": "r2", "cell": "c2", "code_hash": code_hash(Y), "seconds": 1.0}],
        "missing": 0, "seconds": 1.5, "recorded_at": 1.0,
        "environment": {"known": True, "same": False, "differences": [], "changed": [{"name": "numpy", "was": "1.26.4",
                                                                                     "now": "2.1.0"}],
                        "added": [], "removed": [], "counts": {"changed": 1, "added": 0, "removed": 0}},
        "inputs": [{"path": "data.csv", "root": "folder", "cell": "c1", "state": "changed"}]}


def _open(p, tmp_path: Path, records: dict, owner: bool = True):
    files = kinds.render("notebook", {"notebook.ipynb": _notebook()}, "Provenance")
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    browser = _browser(p)
    page = browser.new_page(locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    state = {**OWNER, "permission": "allowed", "kernel": KERNEL} if owner else {
        "enabled": True, "is_owner": False, "can_run": False, "permission": "unset", "kernel": None, "holder": None,
        "reason": "Only the owner runs this CodiCEBook, on the owner's own machine"}
    setup = {"owner": owner, "state": state}
    page.add_init_script(f"window.__setup = {json.dumps(setup)}; window.__records = {json.dumps(records)};"
                         f"window.__detail = {json.dumps(DETAIL)}; window.__redo = {json.dumps(REDO)};" + FAKE + RECORDS)
    page.goto((tmp_path / "index.html").as_uri())
    page.wait_for_function(READY, timeout=20000)
    page.wait_for_timeout(400)
    return browser, page, errors


def _calls(page) -> list:
    return page.evaluate("window.__calls")


def _ran(page) -> list:
    return [call[1] for call in _calls(page) if call[0] in ("run", "open")]


def _tool(page, cell: str, act: str) -> None:
    page.evaluate(f"document.querySelector('.nb-cell[data-cell=\"{cell}\"] [data-act=\"{act}\"]').click()")


def test_marks_come_from_the_recorded_graph_and_where_this_came_from_says_it(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, _records("x = 1", again=False))     # c1's code changed since
        try:
            assert [call[0] for call in _calls(page)] == ["state", "runs"] and _ran(page) == []
            dep = page.locator('.nb-cell[data-cell="c2"] .nb-dep')
            dep.wait_for(state="visible", timeout=5000)
            assert "Depends on cell 1, which changed after this ran" in dep.inner_text()
            assert "is-dep-stale" in page.locator('.nb-cell[data-cell="c2"]').get_attribute("class")
            assert "differs from the one of the last recorded run" in page.locator(".nb-run-bar").inner_text()

            _tool(page, "c2", "provenance")
            panel = page.locator('.nb-cell[data-cell="c2"] .nb-prov')
            page.wait_for_function("document.querySelector('.nb-prov .nb-prov-files') !== null")
            text = panel.inner_text()
            assert "Ran on this machine" in text and "The outputs in the file match this run" in text
            assert "data.csv" in text and "cdcdcdcdcdcd" in text and "2.0 KB" in text
            assert "Python 3.12.14" in text and "bubblewrap" in text
            assert "Installed now: a different environment" in text and "not a measurement" in text
            _tool(page, "c4", "provenance")
            stored = page.locator('.nb-cell[data-cell="c4"] .nb-prov').inner_text()
            assert "Stored in the file" in stored and "has not run or checked them" in stored
            assert "Ran on this machine" not in stored
            assert _ran(page) == [] and errors == []
        finally:
            browser.close()


def test_a_cell_whose_input_file_changed_says_which_and_the_records_are_read_again_when_the_page_is_back(tmp_path):
    records = _records(X, again=False)
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, records)
        try:
            dep = page.locator('.nb-cell[data-cell="c2"] .nb-dep')
            assert dep.is_hidden()
            records["records"][1]["input_changed"] = {"path": "data/heights.csv", "state": "changed"}
            page.evaluate("(found) => { window.__records = found; document.dispatchEvent(new Event('visibilitychange')); }", records)
            dep.wait_for(state="visible", timeout=5000)
            assert dep.inner_text() == "Read the file data/heights.csv, which changed after this ran"
            assert "is-dep-stale" in page.locator('.nb-cell[data-cell="c2"]').get_attribute("class")
            assert _ran(page) == [] and errors == []
        finally:
            browser.close()


def test_what_depends_on_a_cell_and_redo_are_said_first_and_run_only_on_a_click(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, _records(X, again=True))
        try:
            dep = page.locator('.nb-cell[data-cell="c2"] .nb-dep')
            dep.wait_for(state="visible", timeout=5000)
            assert "Depends on cell 1, which ran again after this ran" in dep.inner_text()
            assert "is-dep-stale" not in page.locator('.nb-cell[data-cell="c2"]').get_attribute("class")

            _tool(page, "c1", "downstream")
            bar = page.locator('.nb-cell[data-cell="c1"] .nb-plan')
            bar.wait_for(state="visible", timeout=5000)
            assert "Runs cell 1 and the cells that depend on it: 2" in bar.inner_text()
            assert "Nothing runs until you click" in bar.inner_text() and "About 1.0 s" in bar.inner_text()
            bar.get_by_role("button", name="Cancel").click()
            assert page.locator(".nb-plan").count() == 0 and _ran(page) == []

            _tool(page, "c1", "downstream")
            bar.wait_for(state="visible", timeout=5000)
            bar.get_by_role("button", name="Run them").click()
            page.wait_for_function("window.__calls.filter((c) => c[0] === 'run').length === 2")
            assert [call[1:] for call in _calls(page) if call[0] == "run"] == [["c1", X], ["c2", Y]]

            _tool(page, "c2", "provenance")
            panel = page.locator('.nb-cell[data-cell="c2"] .nb-prov')
            panel.get_by_role("button", name="Redo this").click()
            plan = page.locator('.nb-cell[data-cell="c2"] .nb-plan')
            plan.wait_for(state="visible", timeout=5000)
            said = plan.inner_text()
            assert "Redo the run of cell 2: cells 1, 2, in the order they ran" in said
            assert "numpy 1.26.4 → 2.1.0" in said and "data.csv: changed since" in said
            assert [call[0] for call in _calls(page)].count("run") == 2                 # said, not run
            plan.get_by_role("button", name="Run them").click()
            page.wait_for_function("window.__calls.filter((c) => c[0] === 'run').length === 4")
            assert ["redo", "r2"] in _calls(page) and errors == []
        finally:
            browser.close()


def test_a_viewer_who_is_not_the_owner_gets_no_records(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, _records(X, again=True), owner=False)
        try:
            assert _calls(page) == [["state"]]
            assert page.locator('[data-act="provenance"], [data-act="downstream"]').count() == 0
            assert errors == []
        finally:
            browser.close()
