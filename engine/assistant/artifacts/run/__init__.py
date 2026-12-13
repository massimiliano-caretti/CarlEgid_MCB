"""
Running a code artifact in the browser, offline (docs/ARTIFACTS.md §7 "Run"): Python through a local copy of Pyodide,
JavaScript as a console, each in a Web Worker of a sandboxed runner page on the artifacts origin.

  pyodide.py   the pinned Pyodide release, where its local copy lives (<data_dir>/pyodide/<version>/) and which of
               its files may be served (scripts/install/fetch_pyodide.py downloads it, once, by the owner's command)
  runner.py    the runner page and its scripts (assets/), their Content-Security-Policy (no network but the Pyodide
               folder, WebAssembly allowed, the worker from a blob of the page only), the run limits from the settings
The routes are engine/api/routes/files/artifact_run.py; the panel is interface/js/components/artifact_run.js.
"""
