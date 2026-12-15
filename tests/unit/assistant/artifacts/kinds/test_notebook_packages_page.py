"""
A CodiCEBook's own packages in the page (notebook_packages.js) in a real headless Chromium, against the fake bridge
of test_notebook_kernel_page.py extended with carlegid.kernel.environment:
  - with interface.notebook_environments off (no `environments` in the state) the page shows nothing and asks nothing
    more than before;
  - opening a notebook that declares packages its environment does not have says so, by itself: what it needs and
    what this machine lacks; nothing is built or saved;
  - adding and removing packages writes the notebook's own metadata (codicebook_environment), never runs anything;
    the cells' !pip install lines are offered to be declared, never run;
  - Build saves the list first, then asks the engine (whose interface dialog approves it) and follows the build.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.formats import ipynb
from tests.unit.assistant.artifacts.kinds.test_notebook_kernel_page import FAKE, OWNER, READY, _browser

playwright = pytest.importorskip("playwright.sync_api")

EXTEND = r"""
(() => {
  const k = window.carlegid.kernel, calls = window.__calls;
  window.__env = JSON.parse(JSON.stringify(window.__setup.env || {}));
  k.environment = (build) => {
    calls.push(["environment", !!build]);
    if (build) window.__env = Object.assign({}, window.__env, { building: true });
    else if (window.__env.building && window.__env.then) window.__env = window.__env.then;
    return Promise.resolve(JSON.parse(JSON.stringify(window.__env)));
  };
})();
"""
NOT_BUILT = {"enabled": True, "declared": ["rdkit"], "refused": [], "key": "k1", "built": False, "building": False,
             "missing": ["rdkit"], "present": [], "approved": None, "approvals": 0, "running": None,
             "network": "registries"}


def _notebook(requirements: list[str] | None, install: str = "x = 2") -> str:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [{"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": None, "outputs": [],
                      "source": [install]}]
    if requirements is not None:
        data["metadata"]["codicebook_environment"] = {"requirements": requirements}
    return ipynb.dumps(data)


def _open(p, tmp_path: Path, setup: dict, notebook: str):
    files = kinds.render("notebook", {"notebook.ipynb": notebook}, "Packages")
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
    page.wait_for_timeout(500)
    return browser, page, errors


def _calls(page) -> list:
    return page.evaluate("window.__calls")


def _declared(page) -> list:
    return page.evaluate("(JSON.parse(CodiCEBook.model.head + CodiCEBook.model.tail).metadata.codicebook_environment"
                         " || {}).requirements || []")


def test_off_the_page_shows_and_asks_nothing_more(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": OWNER}, _notebook(["rdkit"]))
        try:
            assert _calls(page) == [["state"]] and page.locator(".nb-pkg").count() == 0
            assert page.locator(".nb-pkg-panel").count() == 0 and errors == []
        finally:
            browser.close()


def test_a_notebook_that_needs_packages_says_so_and_nothing_is_built(tmp_path):
    with playwright.sync_playwright() as p:
        setup = {"owner": True, "state": {**OWNER, "environments": True}, "env": NOT_BUILT}
        browser, page, errors = _open(p, tmp_path, setup, _notebook(["rdkit"]))
        try:
            assert _calls(page) == [["state"], ["environment", False]]           # it reads; nothing is built
            panel = page.locator(".nb-pkg-panel")
            assert panel.is_visible()                                            # it says so by itself
            assert "Not built yet" in panel.inner_text() and "Downloaded when it builds: rdkit" in panel.inner_text()
            assert page.locator(".nb-pkg-chip.is-missing code").all_inner_texts() == ["rdkit"]
            assert "is-warn" in page.locator(".nb-pkg").get_attribute("class")
            assert "Packages · 1" in page.locator(".nb-pkg").inner_text()
            assert page.locator(".nb-pkg-actions button.primary").is_enabled()
            page.screenshot(path=str(tmp_path / "packages-light.png"))
            assert errors == []
        finally:
            browser.close()


def test_declaring_edits_the_notebook_and_install_lines_are_offered_never_run(tmp_path):
    with playwright.sync_playwright() as p:
        setup = {"owner": True, "state": {**OWNER, "environments": True},
                 "env": {**NOT_BUILT, "declared": [], "missing": [], "key": ""}}
        browser, page, errors = _open(p, tmp_path, setup, _notebook(None, "!pip install polars -q\nimport polars"))
        try:
            page.locator(".nb-pkg").click()
            assert page.locator(".nb-pkg-panel").is_visible()
            assert "Cells ask to install: polars" in page.locator(".nb-pkg-ask").inner_text()
            page.locator(".nb-pkg-ask button").click()                            # declared, not installed
            assert _declared(page) == ["polars"]
            page.locator(".nb-pkg-add input").fill("Pandas >= 2, <3  scikit_learn")
            page.locator(".nb-pkg-add button").click()
            assert _declared(page) == ["pandas<3,>=2", "polars", "scikit-learn"] or \
                _declared(page) == ["pandas>=2,<3", "polars", "scikit-learn"]
            page.locator(".nb-pkg-add input").fill("x @ https://example.org/x.whl")
            page.locator(".nb-pkg-add button").click()
            assert "Not a package line" in page.locator(".nb-toast").inner_text()
            page.locator('.nb-pkg-chip button[data-drop="polars"]').click()
            assert "polars" not in _declared(page) and page.locator(".nb-pkg-ask").is_visible()
            assert page.locator(".nb-pkg-chip.is-unsaved").count() == 2
            assert not [call for call in _calls(page) if call[0] in ("run", "open", "publish")]
            assert [call for call in _calls(page) if call[0] == "environment"] == [["environment", False]] * 2
            assert errors == []
        finally:
            browser.close()


def test_build_saves_the_list_first_then_follows_the_build(tmp_path):
    with playwright.sync_playwright() as p:
        done = {**NOT_BUILT, "declared": ["polars", "rdkit"], "missing": ["polars", "rdkit"], "built": True,
                "ok": True, "approved": {"by": "the owner", "at": "2026-12-15T10:00:00+00:00", "key": "k2"}}
        setup = {"owner": True, "state": {**OWNER, "environments": True}, "env": NOT_BUILT}
        browser, page, errors = _open(p, tmp_path, setup, _notebook(["rdkit"]))
        try:
            page.locator(".nb-pkg-add input").fill("polars")
            page.locator(".nb-pkg-add button").click()
            page.evaluate("(done) => { window.__env = Object.assign({}, window.__env, "
                          "{ declared: ['polars', 'rdkit'], then: done }); }", done)
            page.locator(".nb-pkg-actions button.primary").click()
            page.wait_for_function("document.querySelector('.nb-pkg-state').textContent.includes('built and ready')",
                                   timeout=10000)
            calls = [call[0] if call[0] != "environment" else ("build" if call[1] else "env") for call in _calls(page)]
            assert calls.index("publish") < calls.index("build")                 # saved first, then built
            assert "Approved by the owner on 2026-12-15 10:00" in page.locator(".nb-pkg-approved").inner_text()
            assert page.locator(".nb-pkg-actions button.primary").is_disabled()
            assert "is-ok" in page.locator(".nb-pkg").get_attribute("class")
            page.evaluate("document.documentElement.setAttribute('data-theme', 'dark')")
            page.screenshot(path=str(tmp_path / "packages-dark.png"))
            assert errors == []
        finally:
            browser.close()
