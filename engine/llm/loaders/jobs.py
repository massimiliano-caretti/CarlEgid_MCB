"""
Running a conversion the owner consented to (plan.py), one at a time, in memory (a restart forgets the job, never a
finished file):

  - each command runs at the lowest CPU and disk priority (model_folders.low_priority: nice 19 + ionice idle on Linux,
    nice on macOS, IDLE_PRIORITY_CLASS on Windows), offline (HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE), so a chat
    keeps its speed and nothing is downloaded;
  - every output is written as <file>.partial and renamed only when its command succeeded: a half-made GGUF is never
    offered as a model;
  - progress: the converter's own percentages, else the partial file's size against the plan's estimate; status
    changes wake the page's event stream (ConversionJobs.changed), which sends at most one event a second;
  - stop: the command is ended; a partial file goes to CarlEgid's Trash (never deleted), or stays where it is when
    the Trash cannot take it, and the job says where;
  - a finished conversion records its disk throughput (speeds.json, per route) for the next estimate, and refreshes
    the model list (the GGUF shows up as importable, the folder as converted).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.core.i18n import msg
from engine.llm.loaders.plan import OLLAMA
from engine.core.platform import spawn

logger = logging.getLogger(__name__)

WAITING, RUNNING, DONE, FAILED, STOPPED = "waiting", "running", "done", "failed", "stopped"
PERCENT = re.compile(rb"(\d{1,3})%\|")
KEEP = 20
OFFLINE_ENV = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1"}
IDLE_PRIORITY_CLASS = 0x00000040


@dataclass
class ConversionJob:
    id: str
    folder: str
    route: str
    type: str
    plan: dict
    state: str = WAITING
    step: int = 0
    steps: int = 1
    percent: int = 0
    status: str = ""
    error: str = ""
    outputs: list[str] = field(default_factory=list)
    left_partial: str = ""
    started: float = field(default_factory=time.time)
    ended: float = 0.0

    def public(self) -> dict:
        from engine.core.i18n import localization_fields

        data = asdict(self)
        data.pop("plan")
        data.update(localization_fields(self.status, "status_"), **localization_fields(self.error, "error_"))
        return data


def low_priority_command(command: list[str], *, platform: str | None = None, which=shutil.which) -> list[str]:
    """The command wrapped to run at idle priority where a wrapper exists (Linux: ionice idle + nice 19)."""
    platform = platform or sys.platform
    if platform.startswith("linux"):
        prefix = (["ionice", "-c", "3"] if which("ionice") else []) + (["nice", "-n", "19"] if which("nice") else [])
        return prefix + command
    if platform == "darwin" and which("nice"):
        return ["nice", "-n", "19"] + command
    return command


class ConversionJobs:
    def __init__(self, speeds_file: Path, *, launcher: Callable | None = None, trash: Callable[[Path], bool] | None = None,
                 on_done: Callable[[], Any] | None = None, low_priority: bool = True):
        self.speeds_file = Path(speeds_file)
        self._launcher = launcher or self._launch
        self._trash = trash
        self._on_done = on_done
        self.low_priority = low_priority
        self._jobs: list[ConversionJob] = []
        self._tasks: dict[str, asyncio.Task] = {}
        self._process: Any = None
        self._changed = asyncio.Event()

    # ------------------------------------------------------------------ state
    def listed(self) -> list[dict]:
        return [job.public() for job in reversed(self._jobs)]

    def running(self) -> ConversionJob | None:
        return next((job for job in self._jobs if job.state in (WAITING, RUNNING)), None)

    def changed(self) -> asyncio.Event:
        return self._changed

    def _notify(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    def _update(self, job: ConversionJob, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(job, key, value)
        self._notify()

    # ------------------------------------------------------------------ start / stop
    def start(self, plan: dict) -> ConversionJob:
        """Runs the plan (the route checked its token and its problems); RuntimeError while another one runs."""
        if self.running() is not None:
            raise RuntimeError(msg("A conversion is already running: wait for it or stop it"))
        job = ConversionJob(id=uuid.uuid4().hex[:12], folder=plan["folder"], route=plan["route"], type=plan["type"],
                            plan=plan, steps=max(1, len(plan["commands"])))
        self._jobs.append(job)
        del self._jobs[:-KEEP]
        self._tasks[job.id] = asyncio.get_running_loop().create_task(self._run(job))
        self._notify()
        return job

    def stop(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def _launch(self, command: list[str]):
        options: dict[str, Any] = {"stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.STDOUT,
                                   "stdin": asyncio.subprocess.DEVNULL, "env": {**os.environ, **OFFLINE_ENV}}
        if sys.platform == "win32":
            options["creationflags"] = IDLE_PRIORITY_CLASS if self.low_priority else 0
        else:
            options["start_new_session"] = True
        if self.low_priority:
            command = low_priority_command(command)
        return await spawn.start(*command, **options)

    # ------------------------------------------------------------------ the run
    async def _run(self, job: ConversionJob) -> None:
        plan, started = job.plan, time.monotonic()
        step_seconds: list[float] = []
        self._update(job, state=RUNNING, status=msg("Starting"))
        partial = ""
        try:
            Path(plan["output_dir"]).mkdir(parents=True, exist_ok=True)
            if job.route == OLLAMA:
                self._write_modelfile(plan)
            for index, command in enumerate(plan["commands"]):
                output = plan["outputs"][index] if index < len(plan["outputs"]) else ""
                partial = f"{output}.partial" if output else ""
                step_began = time.monotonic()
                self._update(job, step=index + 1, percent=0, status=msg("Step {step} of {steps}", step=index + 1,
                                                                        steps=job.steps))
                await self._command(job, command, partial, self._expected(plan, output))
                if output:
                    os.replace(partial, output)
                    job.outputs.append(output)
                partial = ""
                step_seconds.append(time.monotonic() - step_began)
            self._record_speed(job, time.monotonic() - started, step_seconds)
            self._update(job, state=DONE, percent=100, status=msg("Done"), ended=time.time())
            if self._on_done is not None:
                await _maybe_await(self._on_done())
        except asyncio.CancelledError:
            self._stopped(job, partial)
        except Exception as exc:                        # the job says why; the engine goes on
            logger.warning("Conversion of %s failed: %s", job.folder, exc)
            self._set_aside(job, partial)
            self._update(job, state=FAILED, error=_reason(exc), ended=time.time())
        finally:
            if job.route == OLLAMA:
                self._remove_modelfile(plan)
            self._tasks.pop(job.id, None)

    @staticmethod
    def _expected(plan: dict, output: str) -> int:
        from engine.llm.loaders.plan import BYTES_PER_WEIGHT

        kind = Path(output).stem.rsplit("-", 1)[-1] if output else plan["type"]
        return int(plan["parameters"] * BYTES_PER_WEIGHT.get(kind, 2.0)) or 1

    async def _command(self, job: ConversionJob, command: list[str], partial: str, expected: int) -> None:
        self._process = process = await self._launcher(command)
        tail = b""
        try:
            while True:
                chunk = await process.stdout.read(4096) if process.stdout is not None else b""
                if not chunk:
                    break
                tail = (tail + chunk)[-4000:]
                found = PERCENT.findall(chunk)
                percent = int(found[-1]) if found else _file_percent(partial, expected)
                if percent is not None and percent != job.percent:
                    job.percent = min(99, percent)
                    self._notify()
            code = await process.wait()
        except asyncio.CancelledError:
            await _end(process)
            raise
        finally:
            self._process = None
        if code != 0:
            last = tail.decode(errors="replace").strip().splitlines()[-3:]
            raise RuntimeError(msg("{program} ended with code {code}: {output}", program=Path(command[0]).name,
                                   code=code, output=" / ".join(last)[:400] or "-"))

    def _stopped(self, job: ConversionJob, partial: str) -> None:
        self._set_aside(job, partial)
        self._update(job, state=STOPPED, status=msg("Stopped"), ended=time.time())

    def _set_aside(self, job: ConversionJob, partial: str) -> None:
        """A partial output to the Trash (never deleted); left in place, and named, when the Trash cannot take it."""
        if not partial or not os.path.exists(partial):
            return
        kept = False
        if self._trash is not None:
            try:
                kept = bool(self._trash(Path(partial)))
            except Exception as exc:
                logger.warning("Partial conversion %s not moved to the Trash: %s", partial, exc)
        if not kept:
            job.left_partial = partial

    def _record_speed(self, job: ConversionJob, seconds: float, step_seconds: list[float] | None = None) -> None:
        """MB/s read + written, learnt for the plan's estimate (plan.make_plan): the whole job under its route, or,
        for a GGUF route of two steps (f16, then llama-quantize), the converter's step under the route and
        llama-quantize's under "quantize", so a slow quantize never makes the next plain conversion look slow."""
        plan = job.plan
        size = [os.path.getsize(path) if os.path.exists(path) else 0 for path in job.outputs]
        if job.route != OLLAMA and step_seconds and len(step_seconds) >= 2 and len(size) >= 2:
            measures = {job.route: (plan["source_bytes"] + size[0], step_seconds[0]),
                        "quantize": (size[0] + size[1], step_seconds[1])}
        else:
            measures = {job.route: (plan["source_bytes"] + sum(size), seconds)}
        measures = {key: (moved, took) for key, (moved, took) in measures.items() if took > 1 and moved > 0}
        if not measures:
            return
        try:
            data = json.loads(self.speeds_file.read_text(encoding="utf-8")) if self.speeds_file.is_file() else {}
        except (OSError, ValueError):
            data = {}
        for key, (moved, took) in measures.items():
            data[key] = round(moved / took / 1024 ** 2, 1)
        try:
            self.speeds_file.parent.mkdir(parents=True, exist_ok=True)
            self.speeds_file.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError as exc:
            logger.debug("Conversion speed not saved: %s", exc)

    # ------------------------------------------------------------------ the Ollama route's Modelfile
    @staticmethod
    def _write_modelfile(plan: dict) -> None:
        from engine.llm.catalogue.gguf_import import MODELFILE_MARK

        path = Path(plan["output_dir"]) / "Modelfile.carlegid"
        path.write_text(f"{MODELFILE_MARK}\nFROM {plan['source']}\n", encoding="utf-8")

    @staticmethod
    def _remove_modelfile(plan: dict) -> None:
        from engine.llm.catalogue.gguf_import import remove_modelfile

        path = Path(plan["output_dir"]) / "Modelfile.carlegid"
        if path.exists():
            remove_modelfile(path)


def _reason(exc: Exception) -> str:
    """The failure's text: a localizable message kept as it is, anything else as its text (cut)."""
    first = exc.args[0] if exc.args else None
    return first if isinstance(first, str) and hasattr(first, "key") else str(exc)[:600]


def _file_percent(partial: str, expected: int) -> int | None:
    try:
        return int(100 * os.path.getsize(partial) / expected) if partial else None
    except OSError:
        return None


async def _end(process: Any) -> None:
    if getattr(process, "returncode", None) is not None:
        return
    try:
        process.terminate()
        await asyncio.wait_for(process.wait(), timeout=10)
    except (ProcessLookupError, asyncio.TimeoutError):
        try:
            process.kill()
            await process.wait()
        except ProcessLookupError:
            pass


async def _maybe_await(value: Any) -> None:
    if asyncio.iscoroutine(value):
        await value


__all__ = ["ConversionJob", "ConversionJobs", "DONE", "FAILED", "RUNNING", "STOPPED", "low_priority_command"]
