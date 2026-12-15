"""
A CodiCEBook's second kernel, in the browser (interface.notebook_browser_kernel, off by default): its Python cells run
in the viewer's browser on the Run panel's Pyodide worker (engine/assistant/artifacts/run: the runner page in an
opaque sandbox, no network but the local Pyodide folder, assets/cell.js for one cell), driven by the interface's
artifact_browser_kernel.js. Nothing runs on this machine, so no dialog of the owner's is asked: any viewer of the
notebook may run it in his own browser, and only by a click, while the notebook's own "Run cells" switch is on (its
owner's, runtime/kernel_switch.py; off, the interface starts no worker and nothing is recorded). The engine never runs a cell here: it says whether the
browser kernel is on and what the local copy can import (describe, inside kernel.state), and it RECORDS the owner's
browser runs beside the machine kernel's (runtime/provenance.py), marked backend "browser".

  enabled(services)            the switch AND the Run panel's runner (interface.artifact_run): the browser kernel IS that
                               runner
  describe(services, opened)   {on, ready, reason, pyodide, python, packages: {name: version}, seconds, memory_mb,
                               records, fetch}: ready is the local copy present (scripts/install/fetch_pyodide.py);
                               records: this viewer's runs are recorded (the owner, interface.notebook_run_records > 0)
  environment(data_dir)        the browser kernel's environment as a run record keeps it: Python and the packages of
                               the local copy, "Pyodide <version> (WebAssembly, in the browser)"
  check_records(services, opened)   the run records may be read: the machine kernel's own check, or the browser
                               kernel on for the owner of a CodiCEBook
  record(services, opened, body)    one finished browser run of the owner's, recorded: its code's hashes and names
                               (Python's ast, here), the runs of the same browser session it depended on, its outputs'
                               hashes, its status; the files are the browser's own (in its memory, never this
                               machine's): none is recorded. Rate-limited as the machine kernel's runs
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime import KERNEL
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, require
from engine.assistant.artifacts.runtime.ask import AskLimiter
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

RECORD_PER_MINUTE, RECORD_PER_HOUR = 240, 5000
RECORD_LIMITER = AskLimiter(RECORD_PER_MINUTE, RECORD_PER_HOUR)
MAX_CODE_CHARS = 1_000_000
MAX_OUTPUTS = 512
MAX_SESSIONS = 64
STATUSES = ("ok", "error", "interrupted", "dead")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_SESSIONS: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()   # (store, session) -> its graph


def _interface(services: ConversationStorage) -> Any:
    return getattr(services.settings, "interface", None)


def enabled(services: ConversationStorage) -> bool:
    from engine.assistant.artifacts.run import runner
    return bool(getattr(_interface(services), "notebook_browser_kernel", False)) and runner.limits(services.settings)["on"]


def _data_dir(services: ConversationStorage) -> Path:
    return Path(services.settings.paths.data_dir)


def describe(services: ConversationStorage, opened: Opened) -> dict[str, Any]:
    """What the page needs to offer the browser kernel to this viewer (off: only `on` and the reason)."""
    from engine.assistant.artifacts.run import pyodide, runner
    if str(opened.artifact.get("kind") or "") != "notebook" or KERNEL not in opened.declared:
        return {"on": False, "ready": False, "reason": msg("Only a CodiCEBook runs cells in the browser")}
    if not enabled(services):
        return {"on": False, "ready": False,
                "reason": msg("Running CodiCEBook cells in the browser is off on this CarlEgid "
                              "(Settings: interface.notebook_browser_kernel)")}
    data_dir = _data_dir(services)
    ready = pyodide.available(data_dir)
    found = pyodide.contents(data_dir) if ready else {"python": "", "packages": {}}
    limits = runner.limits(services.settings)
    from engine.assistant.artifacts.runtime.provenance import limit_of
    return {"on": True, "ready": ready, "pyodide": pyodide.VERSION, "python": found["python"],
            "packages": found["packages"], "seconds": limits["seconds"], "memory_mb": limits["memory_mb"],
            "records": bool(opened.viewer.is_owner and limit_of(services) > 0), "fetch": pyodide.FETCH_COMMAND,
            "reason": "" if ready else msg("Python in the browser needs the local copy of Pyodide, which is not on "
                                           "this computer yet: {command}", command=pyodide.FETCH_COMMAND)}


def environment(data_dir: Path | str) -> dict[str, Any]:
    """The browser kernel's environment, the same way now and later ("redo this" compares like with like)."""
    from engine.assistant.artifacts.run import pyodide
    found = pyodide.contents(data_dir)
    return {"python": found["python"], "platform": f"Pyodide {pyodide.VERSION} (WebAssembly, in the browser)",
            "machine": "wasm32", "gpus": [], "packages": dict(found["packages"])}


def environment_id(data_dir: Path | str) -> str:
    """The id of the browser environment installed now ("" without a local copy)."""
    from engine.assistant.artifacts.run import pyodide
    from engine.assistant.artifacts.runtime.provenance import environment_id as identify
    return identify(environment(data_dir)) if pyodide.available(data_dir) else ""


def check_records(services: ConversationStorage, opened: Opened) -> None:
    """The run records (and the dependency graph) may be read: as for the machine kernel, or the browser kernel on
    and the viewer the owner of a CodiCEBook."""
    from engine.assistant.artifacts.runtime import kernel as kernels
    try:
        kernels.check(services, opened)
    except RuntimeRefused:
        if not (enabled(services) and opened.viewer.is_owner and str(opened.artifact.get("kind") or "") == "notebook"
                and KERNEL in opened.declared):
            raise


def check_graph(services: ConversationStorage, opened: Opened) -> None:
    """The names each cell binds and reads (kernel.graph): any viewer who may run the notebook in the browser too."""
    from engine.assistant.artifacts.runtime import kernel as kernels
    try:
        kernels.check(services, opened)
    except RuntimeRefused:
        if not (describe(services, opened)["on"]):
            raise


def code_hash(code: str) -> str:
    """The page's own hash (applice_kit.js CarlEgidKit.hash; the same as notebook_kernel.code_hash, which this module
    does not import: no machine kernel is loaded for a browser run)."""
    data = code.encode("utf-16-le", "surrogatepass")
    value = 2166136261
    for at in range(0, len(data), 2):
        value = ((value ^ (data[at] | data[at + 1] << 8)) * 16777619) & 0xFFFFFFFF
    digits, text = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while True:
        value, rest = divmod(value, 36)
        text = digits[rest] + text
        if not value:
            return text


def _session(store: Path, session: str) -> dict[str, Any]:
    key = (str(store), session)
    found = _SESSIONS.get(key)
    if found is None:
        found = _SESSIONS[key] = {"providers": {}, "environment": ""}
    _SESSIONS.move_to_end(key)
    while len(_SESSIONS) > MAX_SESSIONS:
        _SESSIONS.popitem(last=False)
    return found


def _number(value: Any, low: float, high: float) -> float:
    try:
        return max(low, min(high, float(value)))
    except (TypeError, ValueError):
        return low


def _write(services: ConversationStorage, opened: Opened, body: dict[str, Any]) -> dict[str, Any]:
    from engine.assistant.artifacts.run import pyodide
    from engine.assistant.artifacts.runtime import provenance as records
    from engine.assistant.artifacts.runtime.kernel import cell_names

    limit = records.limit_of(services)
    run_id, session = str(body.get("run") or ""), str(body.get("session") or "")
    if limit <= 0:
        return {"recorded": False, "run": run_id}
    code = body.get("code")
    if not isinstance(code, str) or len(code) > MAX_CODE_CHARS:
        raise RuntimeRefused(413, msg("The cell is longer than {limit} characters", limit=MAX_CODE_CHARS))
    if not TOKEN.match(run_id) or not TOKEN.match(session):
        raise RuntimeRefused(400, msg("Not a run of the browser kernel"))
    status = str(body.get("status") or "")
    if status not in STATUSES:
        raise RuntimeRefused(400, msg("Not a run of the browser kernel"))
    store = records.store_path(services, opened.artifact_id)
    graph = _session(store, session)
    names = cell_names(code)
    depends, unresolved = [], []
    for name in names["uses"][:records.MAX_NAMES]:
        provider = graph["providers"].get(name)
        if provider is not None:
            depends.append({"name": name, **provider})
        else:
            unresolved.append(name)
    cell, key = str(body.get("cell") or "")[:80], code_hash(code)
    if status in ("ok", "error") and len(graph["providers"]) < records.MAX_PROVIDERS:
        for name in names["defines"][:records.MAX_NAMES]:
            graph["providers"][name] = {"run": run_id, "cell": cell, "code_hash": key}
    data_dir = _data_dir(services)
    items: list[dict[str, Any]] = []
    found = environment(data_dir)
    identity = records.environment_id(found)
    if graph["environment"] != identity or not store.exists():           # once per session (and per store)
        graph["environment"] = identity
        items.append({"type": "environment", "id": identity, "captured": round(time.time(), 3), **found})
    outputs = body.get("outputs")
    known = isinstance(outputs, list) and len(outputs) <= MAX_OUTPUTS
    seconds = round(_number(body.get("seconds"), 0.0, 7 * 86400.0), 3)
    finished = time.time()
    count = body.get("count")
    record = {"type": "run", "v": 1, "run": run_id, "cell": cell, "code_hash": key,
              "code_sha256": hashlib.sha256(code.encode("utf-8", "surrogatepass")).hexdigest(),
              "started": round(finished - seconds, 3), "finished": round(finished, 3), "seconds": seconds,
              "count": count if isinstance(count, int) and not isinstance(count, bool) else None, "status": status,
              "error": str(body.get("error") or "")[:200], "limited": bool(body.get("limited")),
              "defines": names["defines"][:records.MAX_NAMES], "uses": names["uses"][:records.MAX_NAMES],
              "parsed": names["parsed"], "depends": depends, "unresolved": unresolved, "session": session,
              "environment": identity,
              "kernel": {"implementation": "Pyodide", "implementation_version": pyodide.VERSION, "ipykernel": "",
                         "python": found["python"]},
              "backend": {"where": "browser", "sandbox": "browser worker (opaque origin)", "isolated": True,
                          "network": "off", "gpu": False, "read_only_folder": ""},
              "files_known": False, "outputs": records.output_entries(outputs) if known else [],
              "outputs_sha256": records.outputs_digest(outputs) if known else ""}
    items.append(records._bounded(record))
    records.append(store, items, limit)
    return {"recorded": True, "run": run_id}


async def record(services: ConversationStorage, opened: Opened, body: dict[str, Any]) -> dict[str, Any]:
    """One finished browser run of the owner's, recorded (the interface sends it when the run ends)."""
    require(opened, KERNEL)
    if str(opened.artifact.get("kind") or "") != "notebook":
        raise RuntimeRefused(403, msg("Only a CodiCEBook runs cells in the browser"))
    if not enabled(services):
        raise RuntimeRefused(403, msg("Running CodiCEBook cells in the browser is off on this CarlEgid "
                                      "(Settings: interface.notebook_browser_kernel)"))
    if not opened.viewer.is_owner:
        raise RuntimeRefused(403, msg("Only the owner's runs are recorded"))
    from engine.assistant.artifacts.runtime.kernel_switch import SWITCHED_OFF, is_on
    if not is_on(services, opened.artifact_id):             # switched off: nothing new recorded
        raise RuntimeRefused(403, msg(SWITCHED_OFF))
    if not RECORD_LIMITER.take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many runs from this CodiCEBook: try again in a minute"))
    return await asyncio.to_thread(_write, services, opened, body if isinstance(body, dict) else {})


__all__ = ["check_graph", "check_records", "code_hash", "describe", "enabled", "environment", "environment_id",
           "record"]
