"""
The run records of a CodiCEBook's machine kernel: what ran, where, with which versions, so a result can be traced
back to the code, the files and the environment that produced it. Recorded by the engine, without the researcher
doing anything, for every run of the kernel (runtime/kernel.py, with interface.notebook_kernel only), the page's and
an MCP client's (notebook_run) alike. Nothing here runs anything: it records, and runtime/provenance_view.py reads.

One record per run that ran (an aborted run, which never started, is not recorded):
    run, cell (the page's anchor), code_hash (the page's FNV, to find the cell) and code_sha256, started / finished
    (wall time) and seconds, count, status (ok | error | interrupted | dead: the kernel stopped under it), error (the
    exception's name), the kernel (session, IPython, ipykernel, Python version), the backend (the sandbox, the network,
    the GPU, the read-only folder), environment (an id: the environment itself is kept once per kernel and referenced),
    inputs / files written: [{path, root, sha256, bytes}] (the files the cell opened through Python, seen by an audit
    hook in the kernel: engine/sandbox/helpers/notebook_kernel.py; a library that reads in C is not seen, and
    files_known is false when the cell failed), outputs: [{kind, mime, sha256, bytes}] and outputs_sha256 (the cell's
    outputs as the page keeps them, so the file's outputs can be checked against the run), and the dependency graph
    of that moment: defines / uses (Python's ast: kernel.cell_names) and depends [{name, run, cell, code_hash}], the
    earlier run of THIS kernel that last defined each name it read (the execution order, not the cells' order: what
    really fed it). Names no recorded run defined are listed as unresolved.

Where: data/codicebook/<artifact id>.runs.jsonl, beside the kernel's writable folder and never inside it (a cell
cannot change its own record), one JSON object per line: {"type": "environment", ...} once per kernel, then {"type":
"run", ...}. Bounded: interface.notebook_run_records runs per notebook (200; 0 = none recorded, the oldest go
first), MAX_STORE_BYTES per notebook, MAX_RECORD_BYTES per record (its lists cut, said in `cut`), MAX_FILES files per
kind, a file hashed only up to MAX_HASH_BYTES (and MAX_HASH_TOTAL per run): a larger one keeps its size and says so.
Files are read by descriptor, never through a link, only inside the notebook's folder and its read-only folder.
The environment (environment()): the Python version, the platform, the GPUs the driver reports and every package
installed in the agent's environment (its dist-info names: nothing imported, nothing run), read by the engine, the
same way now and later, so "redo this" compares like with like. A kernel started in the notebook's own environment
(runtime/kernel_env.py, interface.notebook_environments) records environment_of(): its venv's packages over the
agent's, and notebook_environment {key, requirements}, so "redo this" names a different environment. A Julia or R
kernel (interface.notebook_julia_r; engine/tools/code/notebook_languages.py) records language_environment(): the
language and its version, the kernel package and its version (IJulia, IRkernel), and the packages of the kernel's own
Julia project or R library, read from their files; its runs record the same in their kernel. Its cells' files are not
noted (the audit hook is Python's): files_known is false.
"""

from __future__ import annotations

import asyncio
import glob
import hashlib
import json
import logging
import os
import platform
import re
import stat
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

SUFFIX = ".runs.jsonl"
DEFAULT_RECORDS, MAX_RECORDS = 200, 5000
MAX_STORE_BYTES = 8 * 1024 * 1024
MAX_RECORD_BYTES = 48 * 1024
MAX_FILES = 64                          # files per kind kept in a record
MAX_OUTPUTS = 64
MAX_NAMES = 200
MAX_HASH_BYTES = 256 * 1024 * 1024      # a larger file keeps its size only
MAX_HASH_TOTAL = 1024 * 1024 * 1024     # bytes hashed for one run
MAX_EXPECTED = 512                      # codes waiting for their run (the page may queue a whole notebook)
MAX_PROVIDERS = 5000
BINARY = re.compile(r"^(image/(png|jpeg|gif|webp)|application/pdf)$")
NAME = re.compile(r"[-_.]+")
ROOT_FOLDER, ROOT_READ_ONLY = "folder", "read-only folder"
_LOCKS: dict[str, threading.Lock] = {}
_COUNTS: dict[str, int] = {}
_GUARD = threading.Lock()
_ENVIRONMENTS: dict[str, tuple[tuple, dict]] = {}


def store_path(services: ConversationStorage, artifact_id: str) -> Path:
    from engine.assistant.artifacts.runtime.kernel import FOLDER
    return Path(services.settings.paths.data_dir) / FOLDER / f"{artifact_id}{SUFFIX}"


def limit_of(services: ConversationStorage) -> int:
    value = getattr(getattr(services.settings, "interface", None), "notebook_run_records", DEFAULT_RECORDS)
    try:
        return max(0, min(int(value if value is not None else DEFAULT_RECORDS), MAX_RECORDS))
    except (TypeError, ValueError):
        return DEFAULT_RECORDS


# --------------------------------------------------------------------------- #
# Hashes: the outputs as the page keeps them, files by descriptor
# --------------------------------------------------------------------------- #

def _flat(value: Any, mime: str) -> str:
    text = "".join(str(part) for part in value) if isinstance(value, list) else value if isinstance(value, str) else \
        json.dumps(value, sort_keys=True, ensure_ascii=False)
    return re.sub(r"\s+", "", text) if BINARY.match(mime) else text


def canonical(output: dict) -> dict:
    """An output reduced to what it shows: a stream's text joined (the page keeps lines, the kernel one string),
    an error's name and value, the data by kind (base64 without its line breaks), the assets it was moved to."""
    kind = str(output.get("output_type") or "")
    if kind == "stream":
        return {"stream": str(output.get("name") or ""), "text": _flat(output.get("text") or "", "text/plain")}
    if kind == "error":
        return {"error": str(output.get("ename") or ""), "value": str(output.get("evalue") or "")}
    data = output.get("data") or {}
    shown = {str(mime): _flat(value, str(mime)) for mime, value in sorted(data.items())} if isinstance(data, dict) else {}
    assets = ((output.get("metadata") or {}).get("codicebook") or {}).get("assets") or {}
    moved = {str(mime): str((asset or {}).get("id") or (asset or {}).get("file") or "") for mime, asset in sorted(assets.items())} \
        if isinstance(assets, dict) else {}
    return {"kind": kind, "data": shown, **({"assets": moved} if moved else {})}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def outputs_digest(outputs: list) -> str:
    """One hash of a cell's outputs, the same for the kernel's run and for the .ipynb the page wrote."""
    return _sha(json.dumps([canonical(output) for output in outputs if isinstance(output, dict)], sort_keys=True,
                           ensure_ascii=False))


def output_entries(outputs: list) -> list[dict]:
    found = []
    for output in outputs[:MAX_OUTPUTS]:
        if not isinstance(output, dict):
            continue
        shape = canonical(output)
        mimes = sorted(shape.get("data") or {}) or [shape.get("stream") or shape.get("error") or ""]
        text = json.dumps(shape, sort_keys=True, ensure_ascii=False)
        found.append({"kind": str(output.get("output_type") or ""), "mime": ", ".join(mimes)[:120], "sha256": _sha(text),
                      "bytes": len(text.encode("utf-8", "surrogatepass"))})
    return found


def _inside(path: str, root: Path | None) -> str | None:
    """The path relative to root when the real path lies inside it, else None."""
    if root is None:
        return None
    try:
        real, base = os.path.realpath(path), os.path.realpath(root)
    except (OSError, ValueError):
        return None
    if real == base or not real.startswith(base.rstrip(os.sep) + os.sep):
        return None
    return os.path.relpath(real, base)


def hash_file(path: Path, budget: list[int] | None = None) -> dict[str, Any]:
    """{sha256, bytes} of a regular file opened without following a link, or {bytes?, note} saying why not."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return {"note": "missing"}
    except OSError:
        return {"note": "unreadable"}
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return {"note": "not a file"}
        size = info.st_size
        if size > MAX_HASH_BYTES or (budget is not None and budget[0] < size):
            return {"bytes": size, "note": "too large to hash"}
        digest, read = hashlib.sha256(), 0
        while chunk := os.read(fd, 1 << 20):
            digest.update(chunk)
            read += len(chunk)
        if budget is not None:
            budget[0] -= read
        return {"sha256": digest.hexdigest(), "bytes": read}
    except OSError:
        return {"note": "unreadable"}
    finally:
        os.close(fd)


def file_entries(paths: list, folder: Path, read_only: Path | None, budget: list[int]) -> tuple[list[dict], int]:
    """The files of the notebook's folder and of its read-only folder among `paths`, hashed; (entries, left out)."""
    found, outside = [], 0
    for path in paths:
        relative, root = _inside(str(path), folder), ROOT_FOLDER
        if relative is None:
            relative, root = _inside(str(path), read_only), ROOT_READ_ONLY
        if relative is None:
            outside += 1                    # the sandbox's own /tmp, a cache: not the notebook's data
            continue
        if len(found) >= MAX_FILES:
            continue
        base = folder if root == ROOT_FOLDER else read_only
        found.append({"path": relative[:500], "root": root, **hash_file(Path(base) / relative, budget)})
    return found, outside


# --------------------------------------------------------------------------- #
# The environment: read by the engine, now and later, the same way
# --------------------------------------------------------------------------- #

def _prefix(python: Path) -> Path:
    exe = Path(os.path.expanduser(str(python)))
    try:
        exe = exe.resolve()
    except OSError:
        pass
    return exe.parent.parent


def _python_version(prefix: Path, sites: list[str]) -> str:
    try:
        for line in (prefix / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() in ("version", "version_info"):
                return value.strip()
    except OSError:
        pass
    for meta in sorted(glob.glob(str(prefix / "conda-meta" / "python-3*.json"))):
        found = re.match(r"python-(3\.\d+\.\d+)", Path(meta).name)
        if found:
            return found.group(1)
    found = [re.search(r"python(3\.\d+)", site) for site in sites]
    return next((match.group(1) for match in found if match), "")


def _sites(prefix: Path) -> list[str]:
    found = sorted(path for path in glob.glob(str(prefix / "lib" / "python3*" / "site-packages")) if os.path.isdir(path))
    windows = prefix / "Lib" / "site-packages"
    return found + ([str(windows)] if windows.is_dir() else [])


def _packages(sites: list[str]) -> dict[str, str]:
    packages: dict[str, str] = {}
    for site in sites:
        try:
            names = os.listdir(site)
        except OSError:
            continue
        for name in names:
            for suffix in (".dist-info", ".egg-info"):
                if name.endswith(suffix) and "-" in name:
                    package, _, version = name[:-len(suffix)].rpartition("-")
                    packages.setdefault(NAME.sub("-", package).lower(), version)
    return dict(sorted(packages.items()))


def _gpus() -> list[str]:
    found = []
    for info in sorted(glob.glob("/proc/driver/nvidia/gpus/*/information"))[:8]:
        try:
            model = next((line.split(":", 1)[1].strip() for line in Path(info).read_text().splitlines()
                          if line.startswith("Model:")), "")
        except OSError:
            continue
        if model:
            found.append(model)
    try:
        driver = re.search(r"Kernel Module\s+([\d.]+)", Path("/proc/driver/nvidia/version").read_text())
    except OSError:
        driver = None
    return found + ([f"NVIDIA driver {driver.group(1)}"] if driver and found else [])


def environment(python: Path | str) -> dict[str, Any]:
    """The agent's environment as it is now (cached until a site-packages folder changes)."""
    prefix = _prefix(Path(str(python)))
    sites = _sites(prefix)
    key = tuple((site, os.stat(site).st_mtime_ns) for site in sites if os.path.exists(site))
    cached = _ENVIRONMENTS.get(str(prefix))
    if cached is not None and cached[0] == key:
        return cached[1]
    found = {"python": _python_version(prefix, sites), "platform": f"{platform.system()} {platform.release()}",
             "machine": platform.machine(), "gpus": _gpus(), "packages": _packages(sites)}
    _ENVIRONMENTS[str(prefix)] = (key, found)
    return found


def environment_of(python: Path | str, notebook: dict | None = None) -> dict[str, Any]:
    """The environment a kernel runs in: the agent's (environment()); in a CodiCEBook's own environment (notebook:
    {key, requirements, venv}) its venv's packages over the agent's, and notebook_environment {key, requirements}."""
    found = environment(python)
    if not notebook:
        return found
    packages = {**(found.get("packages") or {}), **_packages(_sites(Path(str(notebook.get("venv") or ""))))}
    return {**found, "packages": dict(sorted(packages.items())),
            "notebook_environment": {"key": str(notebook.get("key") or ""),
                                     "requirements": [str(line) for line in notebook.get("requirements") or []]}}


def language_environment(kernel: Any) -> dict[str, Any]:
    """The environment of a Julia or R kernel (notebook_languages.LanguageKernel): read from its files, nothing run."""
    return {"language": kernel.language, "language_version": kernel.version, "kernel_package": kernel.package,
            "python": "", "platform": f"{platform.system()} {platform.release()}", "machine": platform.machine(),
            "gpus": _gpus(), "packages": dict(kernel.packages)}


def environment_id(found: dict) -> str:
    return _sha(json.dumps(found, sort_keys=True, ensure_ascii=False))[:16]


# --------------------------------------------------------------------------- #
# The store: one JSON line per record, bounded
# --------------------------------------------------------------------------- #

def _lock(path: Path) -> threading.Lock:
    with _GUARD:
        return _LOCKS.setdefault(str(path), threading.Lock())


def load(path: Path) -> tuple[list[dict], dict[str, dict]]:
    """(the runs, oldest first; the environments by id) of a notebook's store; unreadable lines are skipped."""
    runs: list[dict] = []
    environments: dict[str, dict] = {}
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "environment" and item.get("id"):
                    environments[str(item["id"])] = item
                elif item.get("type") == "run" and item.get("run"):
                    runs.append(item)
    except OSError:
        pass
    return runs, environments


def _rewrite(path: Path, runs: list[dict], environments: dict[str, dict]) -> None:
    used = {str(run.get("environment") or "") for run in runs}
    lines = [json.dumps(item, ensure_ascii=False) for key, item in environments.items() if key in used]
    lines += [json.dumps(run, ensure_ascii=False) for run in runs]
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    os.replace(temporary, path)


def append(path: Path, items: list[dict], limit: int) -> None:
    """Appends the lines; the oldest runs (and the environments no run uses) go when the store is over its bounds."""
    if limit <= 0 or not items:
        return
    with _lock(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        if str(path) not in _COUNTS:
            _COUNTS[str(path)] = len(load(path)[0])
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items))
        _COUNTS[str(path)] += sum(1 for item in items if item.get("type") == "run")
        if _COUNTS[str(path)] > limit + max(10, limit // 10) or path.stat().st_size > MAX_STORE_BYTES:
            runs, environments = load(path)
            runs = runs[-limit:]
            while runs and sum(len(json.dumps(run)) + 1 for run in runs) > MAX_STORE_BYTES * 3 // 4:
                runs = runs[len(runs) // 8 + 1:]
            _rewrite(path, runs, environments)
            _COUNTS[str(path)] = len(runs)


def _bounded(record: dict) -> dict:
    """The record under MAX_RECORD_BYTES: its longest lists cut first, said in `cut`."""
    for key in ("uses", "defines", "unresolved", "depends", "outputs", "inputs", "written"):
        if len(json.dumps(record, ensure_ascii=False)) <= MAX_RECORD_BYTES:
            break
        if record.get(key):
            record.setdefault("cut", []).append(key)
            record[key] = record[key][:max(1, len(record[key]) // 4)]
    return record


# --------------------------------------------------------------------------- #
# The recorder of one kernel
# --------------------------------------------------------------------------- #

class Recorder:
    """Follows one kernel (its on_event): the dependency graph of its runs, in the order they ran, and one record per
    run written by a thread, in order. Never raises into the kernel's event stream."""

    def __init__(self, services: ConversationStorage, artifact_id: str, kernel: Any, limit: int, python: Path):
        self.services, self.artifact_id, self.kernel, self.limit, self.python = services, artifact_id, kernel, limit, python
        self.path = store_path(services, artifact_id)
        self.expected: OrderedDict[str, dict] = OrderedDict()   # code_hash -> {sha256, defines, uses, parsed}
        self.providers: dict[str, dict] = {}                     # name -> the run that last defined it
        self.recorded: set[str] = set()
        self.environment: str = ""
        self._chain: asyncio.Future | None = None

    def expect(self, code: str) -> None:
        """A cell about to be queued (runtime/kernel.py execute): its hashes and names, kept for its run's end."""
        from engine.assistant.artifacts.runtime.kernel import cell_names
        from engine.tools.code.notebook_kernel import code_hash
        key = code_hash(code)
        if key in self.expected:
            self.expected.move_to_end(key)
            return
        names = cell_names(code)
        self.expected[key] = {"sha256": _sha(code), "defines": names["defines"][:MAX_NAMES],
                              "uses": names["uses"][:MAX_NAMES], "parsed": names["parsed"]}
        while len(self.expected) > MAX_EXPECTED:
            self.expected.popitem(last=False)

    def event(self, event: dict) -> None:
        try:
            kind = event.get("kind")
            if kind == "done":
                run = self.kernel.runs.get(str(event.get("run") or ""))
                if run is not None:
                    self._finished(run)
            elif kind == "closed":
                for run in list(self.kernel.runs.values()):
                    if run.status == "dead":
                        self._finished(run)
        except Exception:                                   # a record lost is logged, a run is never disturbed
            logger.exception("CodiCEBook %s: a run record could not be made", self.artifact_id)

    def _finished(self, run: Any) -> None:
        if run.run_id in self.recorded:
            return
        self.recorded.add(run.run_id)
        if run.status == "aborted" or (run.status == "dead" and not run.started):
            return                                          # it never started: nothing ran
        code = self.expected.get(run.code_hash)
        if code is None:
            return                                          # not queued through the runtime: nothing to say of it
        depends, unresolved = [], []
        for name in code["uses"]:
            provider = self.providers.get(name)
            if provider is not None:
                depends.append({"name": name, **provider})
            else:
                unresolved.append(name)
        error = next((str(output.get("ename") or "") for output in run.outputs
                      if isinstance(output, dict) and output.get("output_type") == "error"), "")
        status = run.status
        if status == "error" and (run.limited or error == "KeyboardInterrupt" or getattr(run, "interrupted", False)):
            status = "interrupted"
        if run.status in ("ok", "error") and len(self.providers) < MAX_PROVIDERS:
            for name in code["defines"]:
                self.providers[name] = {"run": run.run_id, "cell": run.cell_id, "code_hash": run.code_hash}
        finished = run.finished_at or time.time()
        snapshot = {"type": "run", "v": 1, "run": run.run_id, "cell": run.cell_id, "code_hash": run.code_hash,
                    "code_sha256": code["sha256"], "started": round(finished - (run.seconds or 0.0), 3),
                    "finished": round(finished, 3), "seconds": run.seconds, "count": run.count, "status": status,
                    "error": error, "limited": bool(run.limited), "defines": code["defines"], "uses": code["uses"],
                    "parsed": code["parsed"], "depends": depends, "unresolved": unresolved}
        outputs, files = list(run.outputs), run.files
        self._chain = asyncio.ensure_future(self._write(self._chain, snapshot, outputs, files))

    async def _write(self, before: asyncio.Future | None, snapshot: dict, outputs: list, files: dict | None) -> None:
        if before is not None:
            try:
                await before
            except Exception:
                pass
        try:
            await asyncio.to_thread(self._record, snapshot, outputs, files)
        except Exception:
            logger.exception("CodiCEBook %s: the record of run %s was not written", self.artifact_id, snapshot["run"])

    def _record(self, snapshot: dict, outputs: list, files: dict | None) -> None:
        items = []
        if not self.environment:
            language = getattr(self.kernel, "language_kernel", None)      # Julia, R: their own, not Python's
            found = language_environment(language) if language is not None else \
                environment_of(self.python, getattr(self.kernel, "notebook_environment", None))
            self.environment = environment_id(found)
            items.append({"type": "environment", "id": self.environment, "captured": round(time.time(), 3), **found})
        info = getattr(self.kernel, "info", None) or {}
        described = self.kernel.plan.describe() if getattr(self.kernel, "plan", None) is not None else {}
        read_only = getattr(getattr(self.kernel, "access", None), "folder", None)
        budget = [MAX_HASH_TOTAL]
        record = {**snapshot, "session": str(info.get("session") or ""), "environment": self.environment,
                  "kernel": {"implementation": str(info.get("implementation") or ""),
                             "implementation_version": str(info.get("implementation_version") or ""),
                             "ipykernel": str(info.get("ipykernel") or ""),
                             "language": str(info.get("language") or "python"),
                             "language_version": str(info.get("language_version") or ""),
                             "kernel_package": str(info.get("kernel_package") or ""),
                             "python": str(info.get("language_version") or "")
                             if str(info.get("language") or "python") == "python" else ""},
                  "backend": {"where": "machine", "sandbox": str(described.get("sandbox") or ""),
                              "isolated": bool(described.get("isolated")),
                              "network": str(described.get("network") or "off"), "gpu": bool(described.get("gpu")),
                              "read_only_folder": str(read_only or "")},
                  "files_known": files is not None, "outputs": output_entries(outputs),
                  "outputs_sha256": outputs_digest(outputs)}
        if files is not None:
            written = set(files.get("wrote") or [])
            record["inputs"], outside = file_entries([path for path in files.get("read") or [] if path not in written],
                                                     self.kernel.folder, read_only, budget)
            record["written"], more = file_entries(list(written), self.kernel.folder, None, budget)
            record["files_elsewhere"] = outside + more + int(files.get("more") or 0)
        items.append(_bounded(record))
        append(self.path, items, self.limit)


def attach(services: ConversationStorage, artifact_id: str, kernel: Any) -> Recorder | None:
    """The recorder of a kernel just started (None with interface.notebook_run_records at 0)."""
    limit = limit_of(services)
    if limit <= 0:
        return None
    python = Path(os.path.expanduser(str(services.settings.agent.python_executable)))
    recorder = Recorder(services, artifact_id, kernel, limit, python)
    kernel.on_event = recorder.event
    kernel.recorder = recorder
    return recorder


def expect(kernel: Any, code: str) -> None:
    recorder = getattr(kernel, "recorder", None)
    if recorder is not None:
        recorder.expect(code)
