"""
The code runner's worker (engine/assistant/artifacts/run/assets/worker.js, docs/ARTIFACTS.md §7 "Run") in a real
Web Worker of headless Chromium, with a stand-in for Pyodide that behaves as asyncio does when our interrupt buffer
trips (skipped without a browser): the run ends with the time limit's message and the KeyboardInterrupt that asyncio
raises again out of its event loop is not an uncaught error of the runner page (live check 2026-12-13: a traceback
in the console at every time limit).
"""

from __future__ import annotations

import shutil
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.interface.test_composer_plus import _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")
WORKER = Path(__file__).resolve().parents[2] / "engine" / "assistant" / "artifacts" / "run" / "assets" / "worker.js"

# Pyodide as far as the worker uses it; runPythonAsync spins until the interrupt buffer says SIGINT (2), then fails
# the run and throws the same KeyboardInterrupt again from a timer, as asyncio's Task.__step does
FAKE_PYODIDE = r"""
self.loadPyodide = async () => {
  const dict = () => ({ set() {}, get: () => () => ({ toJs: () => [], destroy() {} }), destroy() {} });
  return {
    _module: { HEAP8: { length: 1 } },
    setInterruptBuffer(buffer) { this.buffer = buffer; },
    globals: { get: (name) => (name === "dict" ? dict : () => "") },
    runPython() {},
    async loadPackagesFromImports() {},
    runPythonAsync() {
      const buffer = this.buffer;
      return new Promise((resolve, reject) => {
        const spin = () => {
          for (let i = 0; i < 5000; i += 1) {
            if (buffer[0] === 2) {
              const text = 'Traceback (most recent call last):\n  File "snippet.py", line 2, in <module>\nKeyboardInterrupt';
              reject(new Error(text));
              setTimeout(() => { throw new Error(text); });
              return;
            }
          }
          setTimeout(spin);
        };
        spin();
      });
    },
  };
};
"""

PAGE = r"""
async () => {
  const base = location.origin + "/";
  const source = "self.CARLEGID_RUN=" + JSON.stringify({ pyodide: base, memoryBytes: 0 }) + ";importScripts(" + JSON.stringify(base + "worker.js") + ");";
  const worker = new Worker(URL.createObjectURL(new Blob([source], { type: "text/javascript" })));
  const messages = [], errors = [];
  worker.onmessage = (event) => messages.push(event.data.type === "limit" ? `limit:${event.data.what}` : event.data.type);
  worker.onerror = (event) => { errors.push(String(event.message)); };
  worker.postMessage({ type: "run", language: "python", code: "while True:\n    pass\n", seconds: 1 });
  await new Promise((resolve) => setTimeout(resolve, 2500));
  worker.terminate();
  return { messages, errors };
}
"""


def test_a_run_over_its_time_ends_quietly(tmp_path):
    shutil.copy(WORKER, tmp_path / "worker.js")
    (tmp_path / "pyodide.js").write_text(FAKE_PYODIDE, encoding="utf-8")
    (tmp_path / "index.html").write_text("<!doctype html><title>runner</title>", encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/index.html", wait_until="domcontentloaded")
            out = page.evaluate(PAGE)
            browser.close()
    finally:
        server.shutdown()
    assert "limit:time" in out["messages"], out
    assert out["errors"] == [] and page_errors == [], (out, page_errors)
