"""
The react kind's component compiled once at publish instead of in every page view: the vendored Babel (3 MB) run by
Node.js in the sandbox of external programs (engine/formats/common/programs.py run_program: no network, writes only
in a temporary folder, resource limits, a time limit), with the runner's own options (assets/react.js compile).

  compile_component(path, code)   Compiled(code) | Compiled(error="App.jsx line 3, column 12: Unexpected token ...")
                                  | None when it cannot run here (no node, the run failed): the page then compiles
                                  in the browser as before, so CarlEgid works on any machine
  factory_file(code)              the compiled module as a script that defines window.__carlegidApp, named by its
                                  sha256 under _build/ (immutable, so a browser caches it for good)

Results are kept in memory (COMPILE_CACHE entries), so validate and render of one publish run Babel once.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from engine.assistant.artifacts.kinds import vendored
from engine.assistant.artifacts.kinds.base import ASSETS

logger = logging.getLogger(__name__)

SCRIPT = Path(__file__).with_name("node") / "compile_jsx.cjs"
NODE_ENV = "CARLEGID_ARTIFACT_NODE"          # "off" = always compile in the page; a path = this node
TIMEOUT_S = 30.0
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
COMPILE_CACHE = 64
_POSITION = re.compile(r"\s*\(\d+:\d+\)\s*$")
FACTORY = "window.__carlegidApp=function(require,module,exports,React,ReactDOM){"


@dataclass(frozen=True)
class Compiled:
    code: str = ""
    error: str = ""


_cache: OrderedDict[str, Compiled] = OrderedDict()
_lock = Lock()


def node_program() -> str | None:
    """The node executable, None when missing or switched off (CARLEGID_ARTIFACT_NODE=off)."""
    chosen = os.environ.get(NODE_ENV, "").strip()
    if chosen.lower() in ("off", "0", "no", "false"):
        return None
    if chosen:
        return chosen if os.path.isfile(chosen) and os.access(chosen, os.X_OK) else None
    from engine.core.platform.program_paths import which
    return which("node") or which("nodejs")


def _error_text(path: str, code: str, found: dict) -> str:
    """'App.jsx line 3, column 19: Unexpected token' and the line itself: short, for a small model to fix."""
    message = str(found.get("message") or "syntax error")
    message = message.split(": ", 1)[1] if message.startswith(("/", path)) and ": " in message else message
    message = _POSITION.sub("", message)
    line, column = found.get("line"), found.get("column")
    if not isinstance(line, int) or line < 1:
        return f"{path}: {message}"
    where = f" line {line}" + (f", column {column + 1}" if isinstance(column, int) else "")
    lines = code.splitlines()
    shown = f"\n  {line} | {lines[line - 1].strip()[:160]}" if line <= len(lines) else ""
    return f"{path}{where}: {message}{shown}"


def _run(node: str, path: str, code: str) -> Compiled | None:
    from engine.formats.common.programs import run_program
    babel = vendored.VENDOR / vendored.FILES["babel"]
    vendored.data("babel")                                   # the pinned sha256 checked before node reads it
    with tempfile.TemporaryDirectory(prefix="carlegid-jsx-") as folder:
        work = Path(folder)
        (work / "in.json").write_text(json.dumps({"path": path, "code": code}), encoding="utf-8")
        run_program([node, str(SCRIPT), str(babel), str(ASSETS / "react.js"), str(work / "in.json"),
                     str(work / "out.json")], work, timeout_s=TIMEOUT_S,
                    readable=[SCRIPT.parent, vendored.VENDOR, ASSETS], max_output_bytes=MAX_OUTPUT_BYTES)
        found = json.loads((work / "out.json").read_text(encoding="utf-8"))
    if found.get("ok"):
        return Compiled(code=str(found.get("code") or ""))
    return Compiled(error=_error_text(path, code, found))


def compile_component(path: str, code: str) -> Compiled | None:
    if len(code.encode("utf-8")) > MAX_SOURCE_BYTES:
        return None
    node = node_program()
    if node is None:
        return None
    key = hashlib.sha256(f"{path}\0{code}".encode("utf-8")).hexdigest()
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    try:
        result = _run(node, path, code)
    except Exception as exc:                                # no sandbox, a timeout, a crash: compile in the page
        logger.warning("The React component was not compiled at publish (%s): the page compiles it", exc)
        return None
    with _lock:
        _cache[key] = result
        while len(_cache) > COMPILE_CACHE:
            _cache.popitem(last=False)
    return result


def factory_file(code: str) -> tuple[str, bytes]:
    """(path, bytes) of the compiled module as a script: the factory on the first line, so the compiled lines (Babel
    keeps them, retainLines) are the component's own lines in an error's stack."""
    data = (FACTORY + code + "\n};\n").encode("utf-8")
    return f"{vendored.BUILD}app.{hashlib.sha256(data).hexdigest()[:16]}.js", data
