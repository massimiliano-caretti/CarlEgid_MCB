"""
The CodiCEBook assistant in a real headless Chromium (notebook_assist.js, notebook_editor.js), against the fake bridge
of test_notebook_kernel_page.py extended with carlegid.assist and the selection notice:
  - Ctrl+Space shows the kernel's names and the completion model's suggestion each under its own heading, the model's
    styled apart (nb-opt-model) with the disclaimer beside it, never mixed with the kernel's (nb-opt-kernel); the model
    is asked with the code cells above as the text before the cell (lib/completion.js's window), only when asked;
  - an answer that comes after the user typed on is never shown;
  - with the assistant off (the engine's state) the model is never asked and no cell offers the code actions;
  - a cell's "Ask CarlEgid" menu sends the code (and its error, for "Fix this error", offered only on a cell whose
    output is an error) as the bridge's selection notice with the action; nothing else is sent.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.formats import ipynb
from tests.unit.assistant.artifacts.kinds.test_notebook_kernel_page import FAKE, KERNEL, OWNER, READY, _browser

playwright = pytest.importorskip("playwright.sync_api")

ASSIST = r"""
(() => {
  const g = window.carlegid, calls = window.__calls;
  g.kernel.complete = (code, pos) => { calls.push(["complete", code, pos]); return Promise.resolve({ matches: ["experiment_rate"], start: pos, end: pos, types: [], running: true }); };
  g.assist = { complete: (prefix, suffix, language) => {
    calls.push(["assist", prefix, suffix, language]);
    return new Promise((resolve) => setTimeout(() => resolve({ completion: "x * 3\nprint(total)", model: "coder:1.5b", reason: "fits" }), window.__delay || 0));
  } };
  g.selection = (text, anchor, action) => { calls.push(["selection", text, anchor, action]); return true; };
})();
"""


def _notebook() -> str:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [
        {"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": None, "outputs": [], "source": ["x = 2"]},
        {"cell_type": "code", "id": "c2", "metadata": {}, "execution_count": 1, "source": ["print(y)"],
         "outputs": [{"output_type": "error", "ename": "NameError", "evalue": "name 'y' is not defined",
                      "traceback": []}]},
        {"cell_type": "code", "id": "c3", "metadata": {}, "execution_count": None, "outputs": [], "source": [""]},
    ]
    return ipynb.dumps(data)


def _open(p, tmp_path: Path, assistant: bool):
    files = kinds.render("notebook", {"notebook.ipynb": _notebook()}, "Assist")
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    browser = _browser(p)
    page = browser.new_page(locale="en-US")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    state = {**OWNER, "permission": "allowed", "kernel": KERNEL, "assistant": assistant}
    page.add_init_script(f"window.__setup = {json.dumps({'owner': True, 'state': state})};" + FAKE + ASSIST)
    page.goto((tmp_path / "index.html").as_uri())
    page.wait_for_function(READY, timeout=20000)
    page.wait_for_timeout(400)
    return browser, page, errors


def _type_in_last_cell(page, text: str) -> None:
    page.evaluate("CodiCEBook.edit(2)")
    page.wait_for_selector(".nb-cm .cm-content", timeout=20000)
    page.keyboard.type(text, delay=20)


def _calls(page, name: str) -> list:
    return [call for call in page.evaluate("window.__calls") if call[0] == name]


def test_the_model_and_the_kernel_are_offered_apart_and_only_when_asked(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, True)
        try:
            page.wait_for_function("CodiCEBookAssist.isOn()")
            _type_in_last_cell(page, "total = ")
            page.wait_for_timeout(300)
            assert _calls(page, "assist") == []                              # never by itself
            page.keyboard.press("Control+Space")
            page.wait_for_selector(".cm-tooltip-autocomplete li.nb-opt-model", timeout=5000)
            box = page.locator(".cm-tooltip-autocomplete")
            headings = box.locator("completion-section").all_inner_texts()
            assert [text.lower() for text in headings] == ["in the kernel's memory now",
                                                           "suggested by the model: invented, not checked"]
            assert box.locator("li.nb-opt-kernel").all_inner_texts() == ["experiment_rate"]
            model = box.locator("li.nb-opt-model")
            assert model.count() == 1 and "x * 3" in model.inner_text() and "not checked" in model.inner_text()
            assert box.locator("li.nb-opt-kernel.nb-opt-model").count() == 0
            prefix, suffix, language = _calls(page, "assist")[-1][1:]
            assert prefix == "x = 2\n\nprint(y)\n\ntotal = " and suffix == "" and language == "python"
            page.wait_for_timeout(250)                                       # CodeMirror ignores keys just after it opens
            page.keyboard.press("ArrowDown")                                 # the model's option, its disclaimer beside
            info = page.wait_for_selector(".cm-completionInfo .nb-suggest-info", timeout=5000)
            assert "Invented by the model" in info.inner_text() and "print(total)" in info.inner_text()
            colours = page.evaluate("""() => [...document.querySelectorAll('.cm-tooltip-autocomplete li')]
                .map((li) => getComputedStyle(li).borderLeftStyle + '|' + getComputedStyle(li).fontStyle)""")
            assert len(set(colours)) == 2                                    # the two kinds never look alike
            page.keyboard.press("Enter")
            assert page.evaluate("CodiCEBook.model.source(2)") == "total = x * 3\nprint(total)"   # accepted on Enter
            assert errors == []
        finally:
            browser.close()


def test_an_answer_older_than_the_cursor_is_never_shown(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, True)
        try:
            page.wait_for_function("CodiCEBookAssist.isOn()")
            page.evaluate("window.__delay = 500")
            _type_in_last_cell(page, "total = ")
            page.keyboard.press("Control+Space")
            page.wait_for_timeout(100)
            page.keyboard.type("1", delay=0)
            page.wait_for_timeout(900)
            assert len(_calls(page, "assist")) == 1
            assert page.locator(".cm-tooltip-autocomplete li.nb-opt-model").count() == 0
            assert errors == []
        finally:
            browser.close()


def test_with_the_assistant_off_the_model_is_never_asked_and_no_cell_offers_it(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, False)
        try:
            _type_in_last_cell(page, "total = ")
            page.keyboard.press("Control+Space")
            page.wait_for_selector(".cm-tooltip-autocomplete li.nb-opt-kernel", timeout=5000)
            page.wait_for_timeout(300)
            assert _calls(page, "assist") == [] and page.locator("li.nb-opt-model").count() == 0
            assert page.locator('[data-act="assist"]').count() == 0
            assert page.evaluate("CodiCEBookAssist.isOn()") is False
            assert errors == []
        finally:
            browser.close()


def test_a_cells_code_actions_go_to_the_chat_as_a_selection_with_the_error_for_fix(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, True)
        try:
            page.wait_for_function("CodiCEBookAssist.isOn()")
            assert page.locator('[data-act="assist"]').count() == 3
            page.evaluate("CodiCEBook.select(0)")
            page.locator('.nb-cell[data-cell="c1"] [data-act="assist"]').click()
            page.wait_for_selector(".nb-assist-menu [role=menuitem]", timeout=5000)
            items = page.locator(".nb-assist-menu [role=menuitem]").all_inner_texts()
            assert items == ["Explain", "Refactor", "Write tests", "Find bugs"]     # no error: no "Fix this error"
            page.keyboard.press("Escape")
            assert page.locator(".nb-assist-menu").count() == 0
            page.evaluate("CodiCEBook.select(1)")
            page.locator('.nb-cell[data-cell="c2"] [data-act="assist"]').click()
            menu = page.locator(".nb-assist-menu")
            assert menu.locator("[role=menuitem]").all_inner_texts()[-1] == "Fix this error"
            assert "nothing is sent until you send it" in menu.inner_text()
            menu.locator("text=Fix this error").click()
            sent = _calls(page, "selection")
            assert len(sent) == 1 and sent[0][3] == "fix"
            assert sent[0][1] == "print(y)\n\nNameError: name 'y' is not defined"
            assert sent[0][2] == {"selector": '.nb-cell[data-cell="c2"]'}
            assert page.locator(".nb-assist-menu").count() == 0
            assert page.evaluate("CodiCEBook.model.cells.length") == 3        # the notebook itself untouched
            assert errors == []
        finally:
            browser.close()
