"""
CodiCEBook widgets in the page (notebook_widgets.js, notebook_widget_controls.js) in a real headless Chromium, against
a fake carlegid bridge that records every call and lets the test send the kernel's comm events: a slider the kernel
opened is drawn by the page's own controls, moving it sends the new value to the kernel (throttled) and the Output
widget's update shows the function's new output; a button's click goes as Jupyter sends it and a callback's print is
shown under it; a widget of another library names it; a reopened notebook shows the saved widgets as saved and
disabled; the widget state is written into the notebook as Jupyter writes it; with the switch off nothing changes;
R's self-contained htmlwidgets are drawn in a closed frame and one needing the network says so.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.formats import ipynb

playwright = pytest.importorskip("playwright.sync_api")

READY = "performance.getEntriesByName('codicebook-all-cells').length > 0 && !!window.CodiCEBookKernel"
VIEW = "application/vnd.jupyter.widget-view+json"
STATE = "application/vnd.jupyter.widget-state+json"

FAKE = r"""
(() => {
  const setup = window.__setup;
  const calls = [], listeners = [];
  window.__calls = calls;
  window.__emit = (event) => listeners.forEach((fn) => fn(event));
  window.carlegid = {
    publish: () => { calls.push(["publish"]); return Promise.resolve({ version: 2 }); },
    capabilities: () => Promise.resolve({ role: setup.owner ? "owner" : "viewer", viewer: { is_owner: setup.owner } }),
    comments: { list: () => Promise.resolve([]), create: () => Promise.resolve({}) },
    storage: { get: () => Promise.resolve(null), set: () => Promise.resolve(null), delete: () => Promise.resolve(null) },
    kernel: {
      state: () => { calls.push(["state"]); return Promise.resolve(setup.state); },
      open: () => { calls.push(["open"]); return Promise.resolve(setup.state.kernel); },
      run: (cell, code) => { calls.push(["run", cell, code]); return Promise.resolve({ run: "r1", cell, code_hash: "x" }); },
      interrupt: () => Promise.resolve({}), close: () => Promise.resolve({ closed: true }),
      ack: (runs) => { calls.push(["ack", runs]); return Promise.resolve({ acknowledged: runs.length }); },
      graph: () => Promise.resolve({ cells: {} }),
      comm: (id, data) => { calls.push(["comm", id, data]); return Promise.resolve({ sent: true }); },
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
OWNER = {"enabled": True, "is_owner": True, "can_run": True, "reason": "", "permission": "allowed", "kernel": KERNEL,
         "switch": {"on": True}, "holder": None, "limits": {"memory_mb": 4096, "cell_s": 7200, "idle_s": 1800, "budget": 1,
                                    "output_bytes": 1048576}, "folder": "/data/codicebook/a1", "widgets": True,
         "widgets_reason": ""}
VIEWER = {"enabled": True, "is_owner": False, "can_run": False, "permission": "unset", "kernel": None, "holder": None,
          "reason": "Only the owner runs this CodiCEBook, on the owner's own machine", "widgets": True}


def _model(name, view, module="@jupyter-widgets/controls", **state):
    return {"_model_name": name, "_view_name": view, "_model_module": module, "_view_module": module,
            "_model_module_version": "2.0.0", "_view_module_version": "2.0.0", **state}


SLIDER = _model("IntSliderModel", "IntSliderView", value=1, min=0, max=5, step=1, description="x",
                continuous_update=True, readout=True, layout="IPY_MODEL_lay", style="IPY_MODEL_sty")
OUTPUT = _model("OutputModel", "OutputView", "@jupyter-widgets/output", outputs=[], msg_id="", layout="IPY_MODEL_lay")
BOX = _model("VBoxModel", "VBoxView", children=["IPY_MODEL_sld", "IPY_MODEL_out"], layout="IPY_MODEL_lay")
LAYOUT = _model("LayoutModel", "LayoutView", "@jupyter-widgets/base", width="20rem")
STYLE = _model("SliderStyleModel", "StyleView", description_width="")


def _view(model_id: str, text: str = "interactive(...)") -> dict:
    return {"output_type": "display_data", "metadata": {},
            "data": {VIEW: {"model_id": model_id, "version_major": 2, "version_minor": 0}, "text/plain": text}}


def _notebook(outputs=None, saved=None, html=None) -> str:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [{"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": 1 if outputs else None,
                      "outputs": outputs or [], "source": ["interact(f, x=IntSlider(1, 0, 5))"]}]
    if html is not None:
        data["cells"].append({"cell_type": "code", "id": "c2", "metadata": {}, "execution_count": 2, "source": ["w"],
                              "outputs": [{"output_type": "display_data", "metadata": {}, "data": {
                                  "text/html": html,
                                  "text/plain": "HTML widgets cannot be represented in plain text (need html)"}}]})
    if saved is not None:
        data["metadata"]["widgets"] = {STATE: {"version_major": 2, "version_minor": 0, "state": saved}}
    return ipynb.dumps(data)


def _browser(p):
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _open(p, tmp_path: Path, setup: dict, notebook: str, theme: str = "light"):
    files = kinds.render("notebook", {"notebook.ipynb": notebook}, "Widgets")
    for name, data in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    browser = _browser(p)
    page = browser.new_page(locale="en-US", color_scheme=theme)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(f"window.__setup = {json.dumps(setup)};" + FAKE)
    page.goto((tmp_path / "index.html").as_uri())
    page.wait_for_function(READY, timeout=20000)
    page.wait_for_timeout(300)
    return browser, page, errors


def _open_comm(page, comm: str, state: dict) -> None:
    page.evaluate("(e) => window.__emit(e)", {"kind": "comm", "op": "open", "comm": comm, "target": "jupyter.widget",
                                              "data": {"state": state, "buffer_paths": []}, "buffers": []})


def _comms(page) -> list:
    return [call for call in page.evaluate("window.__calls") if call[0] == "comm"]


def test_a_slider_the_kernel_opened_moves_a_value_and_its_output_follows(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": OWNER}, _notebook())
        try:
            for comm, state in (("lay", LAYOUT), ("sty", STYLE), ("sld", SLIDER), ("out", OUTPUT), ("box", BOX)):
                _open_comm(page, comm, state)
            page.evaluate("window.__emit({kind: 'queued', run: 'r1', cell: 'c1', code_hash: CarlEgidKit.hash("
                          "CodiCEBook.model.source(0))})")
            page.evaluate("(o) => window.__emit({kind: 'output', run: 'r1', cell: 'c1', output: o, display_id: ''})",
                          _view("box"))
            page.evaluate("window.__emit({kind: 'done', run: 'r1', cell: 'c1', status: 'ok', count: 1, seconds: .1, total: 0})")
            slider = page.locator('.nb-cell[data-cell="c1"] input[type="range"]')
            slider.wait_for()
            assert slider.is_enabled() and slider.input_value() == "1"
            assert page.locator('.nb-cell[data-cell="c1"] .nb-w-readout').inner_text() == "1"
            assert page.locator('.nb-cell[data-cell="c1"] .nb-w-desc').inner_text() == "x"
            assert page.locator('.nb-cell[data-cell="c1"] .nb-w-slider').evaluate("n => n.style.width") == "20rem"
            assert "Not shown" not in page.locator('.nb-cell[data-cell="c1"] .nb-outputs').inner_text()

            slider.fill("3")                                         # the owner moves it
            page.wait_for_function("window.__calls.some((c) => c[0] === 'comm')")
            assert _comms(page)[-1] == ["comm", "sld", {"method": "update", "state": {"value": 3}, "buffer_paths": []}]
            assert page.locator('.nb-cell[data-cell="c1"] .nb-w-readout').inner_text() == "3"
            page.evaluate("(e) => window.__emit(e)", {"kind": "comm", "op": "msg", "comm": "out", "target": "", "buffers": [],
                                                      "data": {"method": "update", "buffer_paths": [], "state": {"outputs": [
                                                          {"output_type": "stream", "name": "stdout", "text": "value 30\n"}]}}})
            output = page.locator('.nb-cell[data-cell="c1"] .nb-w-output')
            output.get_by_text("value 30").wait_for()
            before = len(_comms(page))
            slider.evaluate("""(n) => { for (let i = 0; i < 40; i++) {           // dragged: at most one message per 50 ms
                n.value = String(i % 2 ? 4 : 2); n.dispatchEvent(new Event('input')); } }""")
            page.wait_for_timeout(200)
            assert len(_comms(page)) - before <= 3 and _comms(page)[-1][2]["state"]["value"] == 4

            page.evaluate("CodiCEBookWidgets.write()")                # the notebook's widget state, as Jupyter writes it
            saved = json.loads(page.evaluate("CodiCEBook.model.serialize()"))["metadata"]["widgets"][STATE]
            assert saved["version_major"] == 2 and set(saved["state"]) == {"box", "sld", "out", "lay", "sty"}
            assert saved["state"]["sld"]["model_name"] == "IntSliderModel"
            assert saved["state"]["sld"]["state"]["value"] == 4
            assert saved["state"]["out"]["state"]["outputs"][0]["text"] == "value 30\n"
            assert page.evaluate("CodiCEBook.model.cell(0).outputs[0].data")[VIEW]["model_id"] == "box"

            page.evaluate("window.__emit({kind: 'closed', reason: 'Shut down by the owner', session: 's1'})")
            assert slider.is_disabled()
            assert "The kernel stopped" in page.locator('.nb-cell[data-cell="c1"] .nb-w-top').inner_text()
            assert errors == []
        finally:
            browser.close()


def test_a_button_a_callback_print_and_a_widget_of_another_library(tmp_path):
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": True, "state": OWNER}, _notebook(), theme="dark")
        try:
            _open_comm(page, "btn", _model("ButtonModel", "ButtonView", description="Go", button_style="primary"))
            _open_comm(page, "fig", _model("FigureModel", "FigureView", "jupyterlab-plotly"))
            _open_comm(page, "row", _model("HBoxModel", "HBoxView", children=["IPY_MODEL_btn", "IPY_MODEL_fig"]))
            page.evaluate("window.__emit({kind: 'queued', run: 'r1', cell: 'c1', code_hash: CarlEgidKit.hash("
                          "CodiCEBook.model.source(0))})")
            page.evaluate("(o) => window.__emit({kind: 'output', run: 'r1', cell: 'c1', output: o, display_id: ''})",
                          _view("row", "HBox(children=(Button(...), FigureWidget(...)))"))
            page.evaluate("window.__emit({kind: 'done', run: 'r1', cell: 'c1', status: 'ok', count: 1, seconds: .1, total: 0})")
            button = page.locator('.nb-cell[data-cell="c1"] button.nb-w-button')
            button.wait_for()
            assert button.inner_text() == "Go" and "is-primary" in button.get_attribute("class")
            assert "jupyterlab-plotly" in page.locator(".nb-w-unknown").inner_text()     # named, never a blank
            assert "FigureModel" in page.locator(".nb-w-unknown").inner_text()
            button.click()
            page.wait_for_function("window.__calls.some((c) => c[0] === 'comm')")
            assert _comms(page) == [["comm", "btn", {"method": "custom", "content": {"event": "click"}}]]
            page.evaluate("(e) => window.__emit(e)", {"kind": "comm_output", "comm": "btn", "output": {
                "output_type": "stream", "name": "stdout", "text": "clicked\n"}})
            page.locator(".nb-w-log").get_by_text("clicked").wait_for()
            colour = page.evaluate("getComputedStyle(document.querySelector('.nb-w-unknown')).color")
            assert colour != "rgb(0, 0, 0)"                           # drawn on the dark theme's tokens
            assert errors == []
        finally:
            browser.close()


def test_a_reopened_notebook_shows_the_saved_widgets_as_saved(tmp_path):
    saved = {"lay": {"model_name": "LayoutModel", "model_module": "@jupyter-widgets/base", "model_module_version": "2.0.0",
                     "state": LAYOUT}, "sty": {"model_name": "SliderStyleModel", "model_module": "@jupyter-widgets/controls",
                                               "model_module_version": "2.0.0", "state": STYLE},
             "sld": {"model_name": "IntSliderModel", "model_module": "@jupyter-widgets/controls",
                     "model_module_version": "2.0.0", "state": {**SLIDER, "value": 4}},
             "out": {"model_name": "OutputModel", "model_module": "@jupyter-widgets/output", "model_module_version": "1.0.0",
                     "state": {**OUTPUT, "outputs": [{"output_type": "stream", "name": "stdout", "text": "value 40\n"}]}},
             "box": {"model_name": "VBoxModel", "model_module": "@jupyter-widgets/controls", "model_module_version": "2.0.0",
                     "state": BOX}}
    notebook = _notebook([_view("box")], saved)
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": False, "state": VIEWER}, notebook)
        try:
            slider = page.locator('.nb-cell[data-cell="c1"] input[type="range"]')
            slider.wait_for()
            assert slider.is_disabled() and slider.input_value() == "4"
            cell = page.locator('.nb-cell[data-cell="c1"] .nb-outputs').text_content()
            assert "Stored" in cell and "Saved state of this widget: run its cell to use it" in cell
            assert "value 40" in cell
            slider.evaluate("(n) => { n.disabled = false; n.value = '1'; n.dispatchEvent(new Event('change')); }")
            page.wait_for_timeout(150)
            assert _comms(page) == []                                 # a saved widget never reaches a kernel
            assert errors == []
        finally:
            browser.close()

        off = {**VIEWER, "widgets": False}
        browser, page, errors = _open(p, tmp_path / "off", {"owner": False, "state": off}, notebook)
        try:
            cell = page.locator('.nb-cell[data-cell="c1"] .nb-outputs').inner_text()
            assert "Not shown: it needs a running kernel" in cell and "interactive(...)" in cell     # as before
            assert page.locator(".nb-w-view").count() == 0 and errors == []
        finally:
            browser.close()


def test_r_htmlwidgets_render_self_contained_and_say_what_is_missing(tmp_path):
    script = base64.b64encode(b"document.addEventListener('DOMContentLoaded', function () {"
                              b" document.getElementById('htmlwidget-1').textContent = 'drawn by the widget'; });").decode()
    self_contained = ('<!doctype html><html><head><meta charset="utf-8">'
                      f'<script title="htmlwidgets" src="data:application/javascript;base64,{script}"></script></head>'
                      '<body><div id="htmlwidget-1" class="html-widget">not drawn</div>'
                      '<script type="application/json" data-for="htmlwidget-1">{"x": 1}</script></body></html>')
    from_cdn = ('<div id="htmlwidget-2" class="html-widget"></div>'
                '<script src="https://cdn.example.org/plotly.min.js"></script>')
    with playwright.sync_playwright() as p:
        browser, page, errors = _open(p, tmp_path, {"owner": False, "state": VIEWER}, _notebook(html=self_contained))
        try:
            frame = page.locator('.nb-cell[data-cell="c2"] .nb-htmlwidget iframe')
            frame.wait_for()
            assert frame.get_attribute("sandbox") == "allow-scripts"
            assert "data:application/javascript" not in frame.get_attribute("srcdoc")   # inlined: the page's policy
            page.frame_locator('.nb-cell[data-cell="c2"] .nb-htmlwidget iframe').get_by_text("drawn by the widget").wait_for()
            assert "closed frame" in page.locator('.nb-cell[data-cell="c2"]').inner_text()
            assert errors == []
        finally:
            browser.close()
        browser, page, errors = _open(p, tmp_path / "cdn", {"owner": False, "state": VIEWER}, _notebook(html=from_cdn))
        try:
            cell = page.locator('.nb-cell[data-cell="c2"] .nb-outputs').inner_text()
            assert "cdn.example.org" in cell and "loads nothing from the network" in cell
            assert page.locator("iframe").count() == 0 and errors == []
        finally:
            browser.close()
