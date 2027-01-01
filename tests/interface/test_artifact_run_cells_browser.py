"""
The browser kernel of a CodiCEBook in a real headless Chromium with the REAL local Pyodide (the runner page, its worker
and cell.js of engine/assistant/artifacts/run/assets, served as the engine serves them). Skipped unless
CARLEGID_PYODIDE_DIR names a copy fetched by scripts/install/fetch_pyodide.py (its <version> folder): the copy is
never downloaded by a test.

  - the variables stay from cell to cell on one warm worker; a value, display(), pandas' HTML and a matplotlib figure
    come out as MIME bundles; print() streams;
  - an error comes back as Jupyter's (its name, its value, the cell's frames only);
  - a module the local copy does not hold is named (missing) and nothing is fetched; one it holds is loaded from it;
  - "%matplotlib inline" is dropped, another magic is named and the cell does not run;
  - a cell over its time limit is stopped by Python and the variables are kept.
The first-run and warm-cell times are printed (pytest -s).
"""

from __future__ import annotations

import json
import os
import threading
import time
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from engine.assistant.artifacts.run import pyodide, runner
from tests.interface.test_composer_plus import _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")
COPY = os.environ.get("CARLEGID_PYODIDE_DIR", "")
pytestmark = pytest.mark.skipif(not COPY or not (Path(COPY) / "pyodide.asm.wasm").is_file(),
                                reason="CARLEGID_PYODIDE_DIR does not name a local Pyodide copy")

HOST = r"""<!doctype html><title>host</title><script>
window.__messages = [];
window.addEventListener("message", (event) => { if (event.data && event.data.carlegidRun === 1) window.__messages.push(event.data); });
window.__send = (message) => document.querySelector("iframe").contentWindow.postMessage({ carlegidRun: 1, nonce: "n1", ...message }, "*");
</script><iframe src="/a/_run/runner.html#n=n1&p=ORIGIN"></iframe>"""

# sends one message and waits for its end (done, error, limit, stopped)
STEP = r"""async (message) => {
  const from = window.__messages.length, start = performance.now();
  window.__send(message);
  while (!window.__messages.slice(from).some((m) => ["done", "error", "limit", "stopped", "missing"].includes(m.type))) {
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  return { ms: performance.now() - start, messages: window.__messages.slice(from) };
}"""


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    root = tmp_path_factory.mktemp("served")
    run = root / "a" / "_run"
    run.mkdir(parents=True)
    copy = Path(COPY)
    imports = pyodide.contents(copy.parent.parent)["imports"] if copy.parent.name == pyodide.FOLDER else {}
    if not imports:                                   # a copy outside a data folder: its contents read the same way
        imports = _imports(copy)
    for name in runner.FILES:
        data, _ = runner.runner_file(name, True, imports)
        (run / name).write_bytes(data)
    (root / "a" / "_pyodide").mkdir()
    (root / "a" / "_pyodide" / pyodide.VERSION).symlink_to(copy.resolve(), target_is_directory=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Served, directory=str(root)))
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    (root / "index.html").write_text(HOST.replace("ORIGIN", origin), encoding="utf-8")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        tab = browser.new_page()
        requests: list[str] = []
        tab.on("request", lambda request: requests.append(request.url))
        tab.goto(f"{origin}/index.html")
        tab.wait_for_function("window.__messages.some((m) => m.type === 'ready')", timeout=20000)
        tab.requests = requests
        yield tab
        browser.close()
    server.shutdown()


class _Served(_Quiet):
    """The runner's files with the runner's own policy, the copy's with their types and CORS, as artifact_run.py
    serves them (the worker inherits the policy; the page's origin is opaque)."""

    extensions_map = {**_Quiet.extensions_map, ".mjs": "text/javascript", ".js": "text/javascript",
                      ".wasm": "application/wasm"}

    def end_headers(self):
        if self.path.startswith("/a/_run/"):
            origin = f"http://{self.headers.get('Host')}"
            self.send_header("Content-Security-Policy", runner.policy(origin, origin))
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()


def _imports(copy: Path) -> dict[str, str]:
    data = json.loads((copy / "pyodide-lock.json").read_text(encoding="utf-8"))
    files = {entry.name for entry in copy.iterdir()}
    return {module: name for name, package in data["packages"].items() if package["file_name"] in files
            for module in package.get("imports") or []}


def _cell(page, code: str, seconds: int = 60, kind: str = "cell") -> dict:
    return page.evaluate(STEP, {"type": kind, "code": code, "name": "In[1]", "seconds": seconds, "memoryMb": 1024})


def _kinds(answer: dict) -> list[str]:
    return [message["type"] for message in answer["messages"]]


def test_cells_keep_their_variables_and_their_outputs_are_jupyters(page):
    started = time.monotonic()
    warm = _cell(page, "", kind="warm")
    first = time.monotonic() - started
    assert _kinds(warm)[-1] == "done", warm
    took = _cell(page, "x = 21\nprint('half', x)")
    warm_cell = took["ms"]
    assert [m["text"] for m in took["messages"] if m["type"] == "stdout"] == ["half 21\n"]
    value = _cell(page, "x * 2")
    shown = [m for m in value["messages"] if m["type"] == "display"]
    assert shown and shown[0]["result"] is True and shown[0]["data"]["text/plain"] == "42"
    numpy = _cell(page, "import numpy as np\nimport pandas as pd\nfrom IPython.display import HTML\n"
                        "df = pd.DataFrame({'a': np.arange(3)})\ndisplay(df, HTML('<b>bold</b>'))\ndf.a.sum()")
    shown = [m for m in numpy["messages"] if m["type"] == "display"]
    assert "<table" in shown[0]["data"]["text/html"] and shown[1]["data"]["text/html"] == "<b>bold</b>"
    assert shown[-1]["data"]["text/plain"] == "np.int64(3)" and shown[-1]["result"] is True
    figure = _cell(page, "%matplotlib inline\nimport matplotlib.pyplot as plt\nplt.plot([1, 2, 3])\n")
    pictures = [m for m in figure["messages"] if m["type"] == "display" and "image/png" in m["data"]]
    assert len(pictures) == 1 and pictures[0]["data"]["text/plain"].startswith("<Figure"), _kinds(figure)
    print(f"\nbrowser kernel: Pyodide loaded in {first:.2f} s; a warm cell {warm_cell:.0f} ms; "
          f"numpy + pandas first import {numpy['ms'] / 1000:.2f} s; matplotlib first figure {figure['ms'] / 1000:.2f} s")


def test_errors_and_missing_packages_are_named(page):
    _cell(page, "", kind="warm")
    failed = _cell(page, "def f():\n    return 1 / 0\nf()")
    error = next(m for m in failed["messages"] if m["type"] == "pyerror")
    assert error["ename"] == "ZeroDivisionError" and error["missing"] == ""
    assert any('File "In[1]", line 3' in line for line in error["traceback"])
    assert not any("_pyodide" in line or "pyodide/code" in line for line in error["traceback"])
    before = len(page.requests)
    scipy = _cell(page, "import scipy.stats")
    error = next(m for m in scipy["messages"] if m["type"] == "pyerror")
    assert error["ename"] == "ModuleNotFoundError" and error["missing"] == "scipy"
    assert not [url for url in page.requests[before:] if "scipy" in url]          # nothing is fetched for it
    magic = _cell(page, "!pip install scipy")
    error = next(m for m in magic["messages"] if m["type"] == "pyerror")
    assert error["magic"] == 1 and "pip" in error["evalue"]


def test_a_cell_over_its_time_keeps_the_variables(page):
    _cell(page, "kept = 'yes'")
    stopped = _cell(page, "while True:\n    pass", seconds=2)
    limit = next(m for m in stopped["messages"] if m["type"] == "limit")
    assert limit["what"] == "time" and limit["kept"] is True
    again = _cell(page, "kept")
    assert next(m for m in again["messages"] if m["type"] == "display")["data"]["text/plain"] == "'yes'"
