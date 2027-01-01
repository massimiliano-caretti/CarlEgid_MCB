"""
The runner page of the "Run" panel (docs/ARTIFACTS.md §7 "Run") and its policy.

The interface frames /a/_run/runner.html (on the artifacts origin when it is on) in an OPAQUE sandbox
(sandbox="allow-scripts" and the CSP's own sandbox): the page has no origin of its own, so it reaches neither the
interface, nor any artifact page, nor the artifacts origin's storage. It makes a Web Worker from a blob (a worker
inherits the page's policy) that loads assets/worker.js, which runs the code:

  python       Pyodide from /a/_pyodide/<version>/ (only the local copy; nothing from a CDN)
  javascript   the code evaluated in the worker, console.* captured
  cell         a CodiCEBook's cell on the browser kernel (assets/cell.js, loaded by the worker at its first cell): one
               warm worker keeps the variables between cells; rich outputs (MIME bundles), errors as Jupyter's, the
               packages the local copy holds loaded from it (runner.html carries which: pyodide.contents)

The policy allows the scripts of /a/_run/ and of the Pyodide folder, WebAssembly and eval (Pyodide's own loader
needs both; only the worker evaluates the user's code), and connections to the Pyodide folder ONLY: the code can
fetch nothing else, open no socket, load no other script and frame nothing. The interface checks every message
(its frame, the nonce) and the page checks every message of the worker (its types, sizes).

  RUN_ID, PYODIDE_ID             the first path segments: /a/_run/<file>, /a/_pyodide/<version>/<file>
  FILES                          the runner's own files (assets/)
  runner_file(name, ready, imports)   (bytes, media type) of one of them; runner.html carries the Pyodide folder,
                                 whether the local copy is there and which modules it can import ({module: package})
  policy(origin, ancestor)       the Content-Security-Policy of the runner's files
  limits(settings)               {on, seconds, memory_mb} from interface.artifact_run*
"""

from __future__ import annotations

import json
from functools import cache
from html import escape
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.run import pyodide

RUN_ID = "_run"
PYODIDE_ID = "_pyodide"
ASSETS = Path(__file__).with_name("assets")
FILES = {"runner.html": "text/html", "runner.js": "text/javascript", "worker.js": "text/javascript",
         "cell.js": "text/javascript"}
DEFAULT_SECONDS, MIN_SECONDS, MAX_SECONDS = 60, 5, 600
DEFAULT_MEMORY_MB, MIN_MEMORY_MB, MAX_MEMORY_MB = 1024, 128, 4000


def pyodide_path() -> str:
    """The address of the local copy's folder (versioned, so its files are immutable there)."""
    return f"/a/{PYODIDE_ID}/{pyodide.VERSION}/"


@cache
def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def runner_file(name: str, ready: bool, imports: dict[str, str] | None = None) -> tuple[bytes, str] | None:
    if name not in FILES:
        return None
    text = _asset(name)
    if name == "runner.html":
        listed = escape(json.dumps(imports or {}, sort_keys=True, separators=(",", ":")), quote=True)
        text = text.replace("{{PYODIDE}}", pyodide_path()).replace("{{READY}}", "1" if ready else "0") \
            .replace("{{FETCH}}", pyodide.FETCH_COMMAND).replace("{{IMPORTS}}", listed)
    return text.encode("utf-8"), FILES[name]


def policy(origin: str, ancestor: str) -> str:
    """`origin` scheme://host:port of the request, `ancestor` the one origin that may frame the runner."""
    base = origin.rstrip("/")
    run, copy = f"{base}/a/{RUN_ID}/", f"{base}/a/{PYODIDE_ID}/"
    return "; ".join((
        "sandbox allow-scripts", "default-src 'none'",
        f"script-src {run} {copy} blob: 'unsafe-eval' 'wasm-unsafe-eval'", "worker-src blob:",
        f"connect-src {copy}", "style-src 'unsafe-inline'", "img-src 'none'", "frame-src 'none'",
        "object-src 'none'", "form-action 'none'", "base-uri 'none'", f"frame-ancestors {ancestor}"))


def _clamped(value: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def limits(settings: Any) -> dict[str, Any]:
    """The Run panel's switch and limits (interface.artifact_run, artifact_run_seconds, artifact_run_memory_mb)."""
    interface = getattr(settings, "interface", None)
    return {"on": getattr(interface, "artifact_run", True) is not False,
            "seconds": _clamped(getattr(interface, "artifact_run_seconds", DEFAULT_SECONDS), DEFAULT_SECONDS,
                                MIN_SECONDS, MAX_SECONDS),
            "memory_mb": _clamped(getattr(interface, "artifact_run_memory_mb", DEFAULT_MEMORY_MB), DEFAULT_MEMORY_MB,
                                  MIN_MEMORY_MB, MAX_MEMORY_MB)}
