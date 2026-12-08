"""
Granite-Docling v2 500M (IBM, Apache-2.0): the engine for hard documents (tables, formulas, scans, layout), OFF by
default (knowledge.granite_docling). A page image becomes Markdown with its tables kept as tables.

The model runs in the "carlegid_media" environment (transformers >= 5.23, docling-core: requirements/media.txt)
through engine/sandbox/helpers/granite_docling.py: one worker kept loaded while pages arrive and stopped after
IDLE_S without one (a start that failed is not tried again for START_RETRY_S: the usual reader meanwhile); the
engine never imports torch for it. It uses the GPU when GPU_MIN_FREE_MB of VRAM are free
when it starts (the chat model keeps its memory), else the CPU (knowledge.granite_docling_device).

Two users, both behind the same switch, both falling back to today's path on any failure (logged once):
  engine/knowledge/loaders/documents/pdf.py   knowledge.pdf_extractor: granite_docling (every page), or auto with the
                                              switch on (only the pages whose text layer is poor or absent)
  engine/knowledge/ocr.py                     knowledge.ocr: granite_docling, or auto with the switch on (first, then
                                              Tesseract, then the vision model)

  enabled(settings)            the switch
  worker_for(settings)         the shared worker, None when it cannot run here (why: logged once)
  GraniteDoclingWorker.page_markdown(image) -> Markdown of one page image (blocking; raises GraniteDoclingError)
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

NAME = "granite_docling"
HELPER = Path(__file__).resolve().parents[1] / "sandbox" / "helpers" / "granite_docling.py"
DEFAULT_PYTHON = Path.home() / "miniforge3" / "envs" / "carlegid_media" / "bin" / "python"
MODEL_FOLDER = "granite-docling-v2-500m"
RESULT_PREFIX = "@@RESULT "
GPU_MIN_FREE_MB = 3000             # weights in bf16 (~1.1 GB) + the vision tiles and the KV cache of a dense page
START_TIMEOUT_S = 300.0
START_RETRY_S = 600.0              # a worker that could not start is not started again for this long: the PDF
                                   # extractor asks it for every PDF with a poor page, each start costs seconds
PAGE_TIMEOUT_S = {"cuda": 180.0, "cpu": 1800.0}    # a dense page on a busy CPU takes minutes
IDLE_S = 300.0
DEVICES = ("auto", "cpu", "cuda")


class GraniteDoclingError(RuntimeError):
    """Granite-Docling cannot read now (environment or model missing, worker failure, timeout)."""


def _knowledge(settings: Any = None) -> Any:
    if settings is None:
        try:
            from engine.core.settings import get_settings

            settings = get_settings()
        except Exception:                                    # no readable configuration: the defaults
            return None
    return getattr(settings, "knowledge", settings)


def enabled(settings: Any = None) -> bool:
    """knowledge.granite_docling: auto may use it (pdf_extractor and ocr)."""
    return bool(getattr(_knowledge(settings), "granite_docling", False))


def python_path(settings: Any = None) -> Path:
    """knowledge.granite_docling_python, DEFAULT_PYTHON when empty (a bare name is looked up on the PATH)."""
    configured = str(getattr(_knowledge(settings), "granite_docling_python", "") or "").strip()
    if not configured:
        return DEFAULT_PYTHON
    from engine.core.settings import resolve_executable

    return resolve_executable(configured)


def model_path(settings: Any = None) -> Path:
    """knowledge.granite_docling_model, else <paths.models_dir>/granite-docling-v2-500m."""
    configured = str(getattr(_knowledge(settings), "granite_docling_model", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    root = settings if settings is not None and hasattr(settings, "paths") else None
    if root is None:
        try:
            from engine.core.settings import get_settings

            root = get_settings()
        except Exception:
            root = None
    models = getattr(getattr(root, "paths", None), "models_dir", None) or Path.home() / "models"
    return Path(models) / MODEL_FOLDER


_LOGGED: set[str] = set()


def log_once(reason: str) -> None:
    """A fallback to today's path is said once per process, not once per page."""
    if reason not in _LOGGED:
        _LOGGED.add(reason)
        logger.warning("Granite-Docling not used, the usual reader instead: %s", reason)


def gpu_free_mb() -> int | None:
    """Free VRAM summed over the NVIDIA GPUs (the same query as the other GPU helpers); None when unknown."""
    import asyncio

    from engine.llm.residency.gpu_memory import query_gpu_memory

    try:
        found = asyncio.run(query_gpu_memory())          # called from a worker thread: no loop is running here
    except Exception:
        return None
    return found.free_mb if found.available else None


def pick_device(setting: str, free_mb=None) -> str:
    """cpu | cuda: auto takes the GPU only with GPU_MIN_FREE_MB free (a loaded chat model is never pushed out)."""
    setting = setting if setting in DEVICES else "auto"
    if setting != "auto":
        return setting
    free = (free_mb or gpu_free_mb)()
    return "cuda" if free is not None and free >= GPU_MIN_FREE_MB else "cpu"


class GraniteDoclingWorker:
    def __init__(self, python: Path, model: Path, helper: Path = HELPER, device: str = "auto",
                 max_new_tokens: int = 4096, idle_s: float = IDLE_S):
        self._python, self._model, self._helper = Path(python), Path(model), Path(helper)
        self._device_setting = device
        self.max_new_tokens = max(64, int(max_new_tokens))
        self._idle_s = idle_s
        self.device = ""
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._missing: str | None = None
        self._start_failed: tuple[float, str] | None = None     # (when, why) of a start that failed (START_RETRY_S)

    def missing(self) -> str:
        """"" when the worker can start here, else why not (checked once: the import check takes seconds)."""
        if self._missing is None:
            if not self._python.exists():
                self._missing = f"the carlegid_media environment is missing ({self._python})"
            elif not self._helper.exists():
                self._missing = f"the helper is missing ({self._helper})"
            elif not (self._model / "config.json").is_file():
                self._missing = f"the model is not on this computer ({self._model})"
            else:
                try:
                    check = subprocess.run([str(self._python), "-c", "import transformers, docling_core"],
                                           capture_output=True, timeout=120)
                    self._missing = "" if check.returncode == 0 else \
                        "transformers or docling-core is not installed in the carlegid_media environment"
                except (OSError, subprocess.SubprocessError) as exc:
                    self._missing = f"the carlegid_media environment does not run ({exc})"
        return self._missing

    def page_markdown(self, image: Path) -> str:
        """Markdown of one page image; raises GraniteDoclingError (the worker is stopped on a protocol failure)."""
        reason = self.missing()
        if reason:
            raise GraniteDoclingError(reason)
        with self._lock:
            self._cancel_timer()
            try:
                self._ensure_started()
                self._process.stdin.write(json.dumps({"image": str(image),
                                                      "max_new_tokens": self.max_new_tokens}) + "\n")
                self._process.stdin.flush()
                result = self._read_result(PAGE_TIMEOUT_S.get(self.device, PAGE_TIMEOUT_S["cpu"]))
            except (OSError, ValueError) as exc:
                self._stop()
                raise GraniteDoclingError(f"worker not responding: {exc!r}") from exc
            finally:
                self._schedule_stop()
        if not result.get("ok"):
            raise GraniteDoclingError(str(result.get("error") or "the page was not read"))
        if result.get("truncated"):
            logger.info("Granite-Docling stopped a page at %d tokens (%s)", self.max_new_tokens, image.name)
        return str(result.get("markdown") or "")

    def _ensure_started(self) -> None:
        if self._process and self._process.poll() is None:
            return
        if self._start_failed and time.monotonic() - self._start_failed[0] < START_RETRY_S:
            raise GraniteDoclingError(self._start_failed[1])     # it could not start a moment ago: not tried again yet
        self.device = pick_device(self._device_setting)
        logger.info("Starting the Granite-Docling worker (%s)", self.device)
        from engine.core.temporary_scope import outside
        with outside():                                  # it serves every indexing: never a temporary chat's folders
            self._process = subprocess.Popen(
                [str(self._python), str(self._helper), "--serve", self.device, str(self._model),
                 str(self.max_new_tokens)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1)
        try:
            ready = self._read_result(START_TIMEOUT_S)
            if not ready.get("ready"):
                self._stop()
                raise GraniteDoclingError(ready.get("error") or "the Granite-Docling worker did not start")
        except GraniteDoclingError as exc:
            self._start_failed = (time.monotonic(), str(exc))
            raise
        self._start_failed = None
        self.device = str(ready.get("device") or self.device)

    def _read_result(self, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        found: dict = {}

        def read() -> None:
            for line in self._process.stdout:
                if line.startswith(RESULT_PREFIX):
                    found.update(json.loads(line[len(RESULT_PREFIX):]))
                    return

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(max(0.0, deadline - time.monotonic()))
        if reader.is_alive() or not found:
            self._stop()
            raise GraniteDoclingError("the Granite-Docling worker did not answer in time" if reader.is_alive()
                                      else "the Granite-Docling worker has exited")
        return found

    def _schedule_stop(self) -> None:
        if self._idle_s > 0 and self._process is not None:
            self._timer = threading.Timer(self._idle_s, self.stop)
            self._timer.daemon = True
            self._timer.start()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def kill(self) -> int:
        """Ends the worker now, a page in progress included (the engine is stopping): no lock is taken (the thread
        reading the page holds it); that thread reads the end of the stream and raises GraniteDoclingError. 1 when
        it was running."""
        process = self._process
        if process is None or process.poll() is not None:
            return 0
        process.kill()
        return 1

    def _stop(self) -> None:
        process, self._process = self._process, None
        if process and process.poll() is None:
            try:
                process.stdin.close()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()


_WORKERS: dict[tuple, GraniteDoclingWorker] = {}
_WORKERS_LOCK = threading.Lock()


def worker_for(settings: Any = None) -> GraniteDoclingWorker | None:
    """The shared worker of these settings (one per interpreter/model/device/limit), None when it cannot run here."""
    knowledge = _knowledge(settings)
    key = (str(python_path(settings)), str(model_path(settings)),
           str(getattr(knowledge, "granite_docling_device", "auto") or "auto"),
           int(getattr(knowledge, "granite_docling_max_new_tokens", 4096) or 4096))
    with _WORKERS_LOCK:
        worker = _WORKERS.get(key)
        if worker is None:
            worker = _WORKERS[key] = GraniteDoclingWorker(Path(key[0]), Path(key[1]), device=key[2],
                                                          max_new_tokens=key[3])
    reason = worker.missing()
    if reason:
        log_once(reason)
        return None
    return worker


def stop_workers() -> int:
    """Ends every worker with the engine (engine/app/main.py), a page in progress included; how many were running."""
    with _WORKERS_LOCK:
        workers = list(_WORKERS.values())
    return sum(worker.kill() for worker in workers)


__all__ = ["GraniteDoclingError", "GraniteDoclingWorker", "HELPER", "NAME", "enabled", "log_once", "model_path",
           "pick_device", "python_path", "stop_workers", "worker_for"]
