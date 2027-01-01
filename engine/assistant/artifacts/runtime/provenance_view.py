"""
The run records of a CodiCEBook read back (runtime/provenance.py writes them): for the owner's page (the routes of
engine/api/routes/files/artifact_kernel.py: GET .../kernel/runs, POST .../kernel/redo) and for an MCP client
(notebook_runs). Reading only: nothing here runs a cell, and nothing is called verified that did not run here.

  runs(services, opened, run="")   every record kept, compact (the page's stale marks and its "where this came from"),
                                   each saying where it ran (machine | browser: runtime/browser_kernel.py records the
                                   owner's browser runs), the environments summarised (and the ids of the ones
                                   installed now: environment_now, the machine's; environment_browser, Pyodide's),
                                   the newest run of a cell with the first file it read that is no longer the one it
                                   read (input_changed),
                                   and for each code cell of the SAVED notebook whether
                                   its outputs come from a recorded run and still hash as that run produced them; with
                                   `run`: that record whole, with its environment
  redo(services, opened, run)      "redo this": the known subgraph that produced the run (the earlier runs it depended
                                   on, in the order they ran), its recorded environment against the one installed now
                                   (what differs, named; a browser run against the browser's), and its input files
                                   hashed again (same, changed, missing).
                                   It only SAYS what a redo would run; the page runs it on the owner's click, under the
                                   kernel's usual rules
  mcp_lines(services, artifact_id, text, anchor)   the same records as text, for notebook_runs
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime import browser_kernel
from engine.assistant.artifacts.runtime import provenance as records
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

ENTRY = "notebook.ipynb"
MAX_LISTED = 100                        # package differences named per kind
MAX_STEPS = 200
MAX_LOOK_BYTES = 64 * 1024 * 1024       # bytes hashed for one look at the inputs; the rest is not said, never guessed
MAX_HASHES = 512
COMPACT = ("run", "cell", "code_hash", "status", "error", "started", "finished", "seconds", "count", "session",
           "environment", "depends", "files_known")
_HASHES: dict[tuple, dict] = {}         # (path, inode, size, times) -> hash_file's answer: a file unchanged is read once
KERNELS = ("machine", "browser")        # where a cell's outputs were produced (its metadata.codicebook.kernel)


def _notebook(services: ConversationStorage, artifact_id: str) -> str:
    from engine.assistant.artifacts.service import artifact_service
    store = artifact_service(services).store
    record = store.get(artifact_id)
    if record is None:
        return ""
    return store.read_file(artifact_id, int(record["current_version"]), ENTRY)[0].decode("utf-8", errors="replace")


def _summary(environment: dict) -> dict[str, Any]:
    return {"id": environment.get("id"), "captured": environment.get("captured"), "python": environment.get("python"),
            "language": environment.get("language") or "python", "language_version": environment.get("language_version"),
            "kernel_package": environment.get("kernel_package"),
            "platform": environment.get("platform"), "machine": environment.get("machine"),
            "gpus": environment.get("gpus") or [], "packages": len(environment.get("packages") or {})}


def _compact(run: dict, previous: dict | None) -> dict[str, Any]:
    found = {key: run.get(key) for key in COMPACT}
    found["inputs"] = len(run.get("inputs") or [])
    found["written"] = len(run.get("written") or [])
    found["outputs"] = len(run.get("outputs") or [])
    found["same_as_before"] = None if previous is None else previous.get("outputs_sha256") == run.get("outputs_sha256")
    found["where"] = _where(run)
    return found


def _where(run: dict) -> str:
    """machine | browser: where the run ran (records before the browser kernel say nothing: the machine)."""
    return "browser" if (run.get("backend") or {}).get("where") == "browser" else "machine"


def _with_previous(runs: list[dict]) -> list[tuple[dict, dict | None]]:
    """Each run with the run before it of the same cell and the same code (None: the first of its kind)."""
    last: dict[tuple, dict] = {}
    paired = []
    for run in runs:
        key = (run.get("cell"), run.get("code_sha256"))
        paired.append((run, last.get(key)))
        if run.get("status") == "ok":
            last[key] = run
    return paired


def file_cells(text: str, runs: list[dict]) -> dict[str, dict]:
    """anchor -> {run, recorded, matches}: whether a code cell's saved outputs come from a recorded run of this machine
    and still hash as that run produced them (matches None: no record to compare with, "stored in the file")."""
    from engine.assistant.artifacts.runtime.notebook_cells import anchor
    from engine.formats import ipynb

    if not text:
        return {}
    by_id = {str(run.get("run")): run for run in runs}
    found: dict[str, dict] = {}
    for index, cell in enumerate(ipynb.parse(text).data["cells"]):
        if cell.get("cell_type") != "code" or not cell.get("outputs"):
            continue
        mark = (cell.get("metadata") or {}).get("codicebook")
        run_id = str(mark.get("run") or "") if isinstance(mark, dict) and mark.get("kernel") in KERNELS else ""
        record = by_id.get(run_id)
        matches = None if record is None else records.outputs_digest(cell.get("outputs") or []) == record.get("outputs_sha256")
        found[anchor(cell, index)] = {"run": run_id, "recorded": record is not None, "matches": matches}
    return found


def read(services: ConversationStorage, artifact_id: str, run: str = "") -> dict[str, Any]:
    runs, environments = records.load(records.store_path(services, artifact_id))
    if run:
        found = next((item for item in runs if item.get("run") == run), None)
        if found is None:
            raise RuntimeRefused(404, msg("No record of that run is kept any more"))
        return {"record": found, "environment": environments.get(str(found.get("environment") or ""))}
    text = _notebook(services, artifact_id)
    moved = changed_inputs(services, artifact_id, runs)
    return {"records": [{**_compact(item, previous), "input_changed": moved.get(str(item.get("run")))}
                        for item, previous in _with_previous(runs)],
            "environments": {key: _summary(item) for key, item in environments.items()},
            "cells": file_cells(text, runs), "limit": records.limit_of(services),
            "environment_now": records.environment_id(_present(services, artifact_id, _language(text))),
            "environment_browser": browser_kernel.environment_id(services.settings.paths.data_dir)}


def _python(services: ConversationStorage) -> Path:
    return Path(os.path.expanduser(str(services.settings.agent.python_executable)))


def _language(text: str) -> str:
    """The language of a notebook's text ("python" when it has none or does not parse)."""
    from engine.formats import ipynb
    try:
        return ipynb.language_key(ipynb.parse(text).data) if text else "python"
    except ipynb.NotebookError:
        return "python"


def _present(services: ConversationStorage, artifact_id: str, language: str = "python") -> dict[str, Any]:
    """The environment a kernel of this notebook would have now: the agent's, or the notebook's own one
    (runtime/kernel_env.py, interface.notebook_environments); a Julia or R notebook's, its language's
    (engine/tools/code/notebook_languages.py: what is missing gives an empty one)."""
    from engine.assistant.artifacts.runtime.kernel_env import enabled, present
    if language != "python":
        from engine.tools.code.notebook_languages import KernelMissing, kernel_for
        try:
            return records.language_environment(kernel_for(language, getattr(services.settings, "interface", None)))
        except KernelMissing:
            return {"language": language}
    return present(services, artifact_id) if enabled(services) else records.environment(_python(services))


def _label(environment: dict | None) -> str:
    found = (environment or {}).get("notebook_environment")
    if not isinstance(found, dict):
        return "-"
    return f"{found.get('key') or '?'} ({', '.join(found.get('requirements') or []) or '-'})"


async def runs(services: ConversationStorage, opened: Opened, run: str = "") -> dict[str, Any]:
    browser_kernel.check_records(services, opened)
    return await asyncio.to_thread(read, services, opened.artifact_id, str(run or "")[:80])


# --------------------------------------------------------------------------- #
# Redo this
# --------------------------------------------------------------------------- #

def compare(recorded: dict | None, present: dict) -> dict[str, Any]:
    """What differs between the environment a run had and the one installed now, named."""
    if not recorded:
        return {"known": False, "same": False, "differences": [], "changed": [], "added": [], "removed": []}
    differences = [{"what": key, "was": recorded.get(key), "now": present.get(key)}
                   for key in ("language", "language_version", "kernel_package", "python", "platform", "machine",
                               "gpus") if recorded.get(key) != present.get(key)]
    if _label(recorded) != _label(present):                 # the notebook's own environment (runtime/kernel_env.py)
        differences.append({"what": "notebook environment", "was": _label(recorded), "now": _label(present)})
    was, now = recorded.get("packages") or {}, present.get("packages") or {}
    changed = [{"name": name, "was": was[name], "now": now[name]} for name in sorted(was) if name in now and was[name] != now[name]]
    added = [{"name": name, "now": now[name]} for name in sorted(now) if name not in was]
    removed = [{"name": name, "was": was[name]} for name in sorted(was) if name not in now]
    return {"known": True, "same": not (differences or changed or added or removed), "differences": differences,
            "changed": changed[:MAX_LISTED], "added": added[:MAX_LISTED], "removed": removed[:MAX_LISTED],
            "counts": {"changed": len(changed), "added": len(added), "removed": len(removed)}}


def subgraph(run: dict, runs: list[dict]) -> tuple[list[dict], int]:
    """The runs that produced `run` (it included), in the order they ran, one per cell; (steps, runs no longer kept)."""
    by_id = {str(item.get("run")): item for item in runs}
    order = {str(item.get("run")): at for at, item in enumerate(runs)}      # the store keeps the order they ended
    seen, missing, stack, chosen = set(), 0, [run], []
    while stack and len(chosen) < MAX_STEPS:
        item = stack.pop()
        if str(item.get("run")) in seen:
            continue
        seen.add(str(item.get("run")))
        chosen.append(item)
        for edge in item.get("depends") or []:
            found = by_id.get(str(edge.get("run")))
            if found is None:
                missing += 1
            elif str(found.get("run")) not in seen:
                stack.append(found)
    steps, cells = [], set()
    for item in sorted(chosen, key=lambda kept: order.get(str(kept.get("run")), 0)):
        if item.get("cell") in cells:
            continue
        cells.add(item.get("cell"))
        steps.append({"run": item.get("run"), "cell": item.get("cell"), "code_hash": item.get("code_hash"),
                      "seconds": item.get("seconds") or 0, "status": item.get("status"), "finished": item.get("finished")})
    return steps, missing


def _input_state(entry: dict, recorded_folder: str, folder: Path, read_only: str | None, hashed: Any) -> dict[str, Any]:
    """One recorded input file against the disk now: {state: same | changed | missing | not checked, now, why};
    `hashed(path)` answers like records.hash_file."""
    if entry.get("root") == records.ROOT_READ_ONLY and (not read_only or read_only != recorded_folder):
        return {"state": "not checked", "why": "folder"}
    base = Path(folder if entry.get("root") == records.ROOT_FOLDER else read_only)
    target = os.path.normpath(os.path.join(base, str(entry.get("path") or "")))
    if records._inside(target, base) is None:
        return {"state": "not checked", "why": "outside"}
    now = hashed(Path(target))
    state = ("missing" if now.get("note") == "missing" else "not checked" if not now.get("sha256") or not entry.get("sha256")
             else "same" if now["sha256"] == entry["sha256"] else "changed")
    return {"state": state, "now": now.get("sha256"), "why": now.get("note") or ""}


def _folders(services: ConversationStorage, artifact_id: str) -> tuple[Path, str | None]:
    from engine.assistant.artifacts.runtime.kernel import folder_of
    from engine.assistant.artifacts.runtime.kernel_access import folder_of_settings
    return folder_of(services, artifact_id), folder_of_settings(services, artifact_id)


def _check_inputs(services: ConversationStorage, artifact_id: str, steps: list[dict], by_id: dict) -> list[dict]:
    """The recorded input files of the steps hashed again: same, changed, missing, or not checked (and why)."""
    folder, read_only = _folders(services, artifact_id)
    budget, checked, seen = [records.MAX_HASH_TOTAL], [], set()
    for step in steps:
        run = by_id.get(str(step["run"])) or {}
        recorded_folder = str((run.get("backend") or {}).get("read_only_folder") or "")
        for entry in run.get("inputs") or []:
            key = (entry.get("root"), entry.get("path"))
            if key in seen:
                continue
            seen.add(key)
            checked.append({"path": entry.get("path"), "root": entry.get("root"), "cell": step["cell"], "was": entry.get("sha256"),
                            **_input_state(entry, recorded_folder, folder, read_only,
                                           lambda path: records.hash_file(path, budget))})
    return checked


def _hash_once(path: Path, budget: list[int]) -> dict[str, Any]:
    """records.hash_file, kept while the file's inode, size and times stay the same."""
    try:
        info = os.lstat(path)
    except OSError:
        return records.hash_file(path, budget)
    key = (str(path), info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    found = _HASHES.get(key)
    if found is None:
        found = records.hash_file(path, budget)
        if found.get("sha256"):
            while len(_HASHES) >= MAX_HASHES:
                _HASHES.pop(next(iter(_HASHES)), None)
            _HASHES[key] = found
    return found


def changed_inputs(services: ConversationStorage, artifact_id: str, runs: list[dict]) -> dict[str, dict]:
    """run -> {path, state: changed | missing} of the first file the newest run of each cell read that is not that file
    any more: its outputs come from other data. A file not checked is not named."""
    newest = {str(run.get("cell")): run for run in runs}
    if not any(run.get("inputs") for run in newest.values()):
        return {}
    folder, read_only = _folders(services, artifact_id)
    budget, found = [MAX_LOOK_BYTES], {}
    for run in newest.values():
        recorded_folder = str((run.get("backend") or {}).get("read_only_folder") or "")
        for entry in run.get("inputs") or []:
            state = _input_state(entry, recorded_folder, folder, read_only, lambda path: _hash_once(path, budget))["state"]
            if state in ("changed", "missing"):
                found[str(run.get("run"))] = {"path": str(entry.get("path") or ""), "state": state}
                break
    return found


def plan_redo(services: ConversationStorage, artifact_id: str, run_id: str) -> dict[str, Any]:
    runs_kept, environments = records.load(records.store_path(services, artifact_id))
    run = next((item for item in runs_kept if item.get("run") == run_id), None)
    if run is None:
        raise RuntimeRefused(404, msg("No record of that run is kept any more"))
    steps, missing = subgraph(run, runs_kept)
    recorded = environments.get(str(run.get("environment") or ""))
    present = (browser_kernel.environment(services.settings.paths.data_dir) if _where(run) == "browser"
               else _present(services, artifact_id, str((recorded or {}).get("language") or "python")))
    by_id = {str(item.get("run")): item for item in runs_kept}
    return {"run": run_id, "steps": steps, "missing": missing, "seconds": round(sum(step["seconds"] for step in steps), 2),
            "environment": compare(recorded, present), "recorded_at": recorded.get("captured") if recorded else None,
            "inputs": _check_inputs(services, artifact_id, steps, by_id)}


async def redo(services: ConversationStorage, opened: Opened, run: str) -> dict[str, Any]:
    browser_kernel.check_records(services, opened)
    return await asyncio.to_thread(plan_redo, services, opened.artifact_id, str(run or "")[:80])


# --------------------------------------------------------------------------- #
# For an MCP client (notebook_runs)
# --------------------------------------------------------------------------- #

def mcp_lines(services: ConversationStorage, artifact_id: str, text: str, number_of: Any, shown: int = 30) -> list[str]:
    """The records as lines: the newest `shown`, each with its cell's number now, its status, time, environment, files
    and what it depended on; then the environments, and whether each cell's saved outputs match their run."""
    kept, environments = records.load(records.store_path(services, artifact_id))
    if not kept:
        return ["Run records: none kept on this machine for this notebook (interface.notebook_run_records, "
                f"{records.limit_of(services)} per notebook)."]
    lines = [f"Run records on this machine: {len(kept)} kept (the newest {min(shown, len(kept))} shown, newest first)."]
    for run, previous in reversed(_with_previous(kept)[-shown:]):
        cell = number_of(str(run.get("cell") or ""))
        where = f"cell {cell}" if cell else f"a cell no longer in the notebook (id {run.get('cell')})"
        where += " (in the browser, Pyodide)" if _where(run) == "browser" else ""
        line = (f"- run {run.get('run')} {where}: {run.get('status')}"
                + (f" ({run.get('error')})" if run.get("error") else "")
                + f", {float(run.get('seconds') or 0):.1f} s, ended {_when(run.get('finished'))}, "
                f"code sha256 {str(run.get('code_sha256') or '')[:12]}, environment {run.get('environment')}")
        inputs = [f"{item.get('path')} ({str(item.get('sha256') or item.get('note') or '')[:12]})"
                  for item in run.get("inputs") or []]
        line += ("; read " + ", ".join(inputs[:8]) + (" ..." if len(inputs) > 8 else "")) if inputs else \
            ("; files read: not known (the cell failed)" if not run.get("files_known") else "")
        written = [str(item.get("path")) for item in run.get("written") or []]
        line += f"; wrote {', '.join(written[:8])}" if written else ""
        depends = sorted({f"cell {number_of(str(edge.get('cell'))) or '?'} ({edge.get('name')})"
                          for edge in run.get("depends") or []})
        line += f"; depended on {', '.join(depends[:12])}" if depends else ""
        if previous is not None:
            line += "; same outputs as the run before of this code" if previous.get("outputs_sha256") == \
                run.get("outputs_sha256") else "; outputs DIFFER from the run before of this code"
        lines.append(line)
    for key, environment in environments.items():
        found = _summary(environment)
        runtime = f"Python {found['python']}" if found["language"] == "python" else \
            f"{found['language']} {found['language_version']} ({found['kernel_package']})"
        lines.append(f"Environment {key}: {runtime}, {found['platform']} {found['machine']}, "
                     f"{found['packages']} packages" + (f", {', '.join(found['gpus'])}" if found["gpus"] else ""))
    for anchor_, state in file_cells(text, kept).items():
        said = ("outputs stored in the file: no run record on this machine" if not state["recorded"]
                else "outputs match the recorded run" if state["matches"] else
                "outputs in the file DIFFER from what the recorded run produced")
        lines.append(f"- cell {number_of(anchor_) or '?'}: {said} ({state['run'] or 'no run mark'})")
    return lines


def _when(stamp: Any) -> str:
    from datetime import datetime
    try:
        return datetime.fromtimestamp(float(stamp)).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return "?"


__all__ = ["compare", "file_cells", "mcp_lines", "plan_redo", "read", "redo", "runs", "subgraph"]
