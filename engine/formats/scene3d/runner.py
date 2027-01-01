"""
One Blender job of a 3D scene, in the task sandbox (engine/sandbox/core: plan_for / run_sandboxed, as create_3d_model
runs Blender): network off; writable only the job folder and the shader cache; readable the Blender install, the
Blender side of this package, the user's MPFB extension and its data, and the assets folder; the GPU devices only
when the render uses them (EEVEE through Vulkan needs /dev/nvidia* or /dev/dri, bound with the sandbox's gpu option).
Progress comes from Blender's own lines (`SCENE3D {json}`, blender_side/main.py) as they are printed; a Stop or a
timeout ends the whole process group (run_process); a non-zero exit or an "error" line is a clear failure.

    blender_command(blender, plan_path, script)  the argv (script: main.py, or object_job.py for an object built
                                                 by code the model wrote)
    ProgressReader(on_event)                     bytes in, parsed events out (one call per SCENE3D line)
    run_blender(context, ...) -> BlenderRun      the sandboxed run
    gpu_usable()                                 a GPU device node exists (else: Cycles on the CPU, with a note)
"""

from __future__ import annotations

import glob
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

MAIN = Path(__file__).resolve().parent / "blender_side" / "main.py"
OBJECT_JOB = MAIN.parent / "object_job.py"
PREFIX = "SCENE3D "
OUTPUT_TAIL = 1500


def blender_command(blender: str, plan_path: Path, script: Path = MAIN) -> list[str]:
    """The argv of one job: no user preferences, no scripts inside .blend files, the plan after "--"."""
    return [blender, "--background", "--factory-startup", "--disable-autoexec", "--python", str(script), "--",
            str(plan_path)]


def parse_line(line: str) -> dict | None:
    """A SCENE3D progress event, None for any other line (Blender's own logging)."""
    line = line.strip()
    if not line.startswith(PREFIX):
        return None
    try:
        event = json.loads(line[len(PREFIX):])
    except ValueError:
        return None
    return event if isinstance(event, dict) and isinstance(event.get("event"), str) else None


class ProgressReader:
    """Feeds on raw output chunks, keeps partial lines, calls on_event for every complete SCENE3D line."""

    def __init__(self, on_event: Callable[[dict], None] | None = None):
        self.on_event = on_event
        self.events: list[dict] = []
        self._pending = b""

    def feed(self, chunk: bytes) -> None:
        self._pending += chunk
        *lines, self._pending = self._pending.split(b"\n")
        for raw in lines:
            event = parse_line(raw.decode("utf-8", "replace"))
            if event is None:
                continue
            self.events.append(event)
            if self.on_event is not None:
                self.on_event(event)

    def last(self, kind: str) -> dict | None:
        return next((event for event in reversed(self.events) if event.get("event") == kind), None)


@dataclass
class BlenderRun:
    code: int
    events: list[dict] = field(default_factory=list)
    output_tail: str = ""
    seconds: float = 0.0
    timed_out: bool = False

    @property
    def error(self) -> str:
        """Why the job failed ("" when it worked): Blender's own error line first, then the exit."""
        failed = next((e for e in reversed(self.events) if e.get("event") == "error"), None)
        if failed:
            return str(failed.get("message") or "Blender reported an error")
        if self.timed_out:
            return "Blender did not finish within its time limit (the time the call had left)"
        if self.code != 0:
            return f"Blender stopped with exit code {self.code}: {self.output_tail[-400:].strip()}"
        if not any(e.get("event") == "done" for e in self.events):
            return "Blender ended without finishing the video"
        return ""

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def too_slow(self) -> bool:
        """Stopped early: the frames' real pace said it would not finish in the time the call has."""
        return any(e.get("event") == "error" and e.get("kind") == "too_slow" for e in self.events)

    @property
    def out_of_time(self) -> bool:
        """Stopped for time (too slow, or past its time limit): a faster render may still fit, never the CPU."""
        return self.too_slow or self.timed_out

    @property
    def gpu_memory(self) -> bool:
        """The GPU ran short of memory (a black frame, or too little free before the start): Cycles may redo it."""
        return any(e.get("event") == "error" and e.get("kind") == "gpu_memory" for e in self.events)

    def first(self, kind: str) -> dict:
        return next((e for e in self.events if e.get("event") == kind), {})

    def frame_seconds(self) -> list[float]:
        return [float(e.get("seconds") or 0.0) for e in self.events if e.get("event") == "frame"]


def gpu_usable() -> bool:
    """A GPU device node Blender could render on (NVIDIA, or a DRM render node)."""
    return os.path.exists("/dev/nvidia0") or bool(glob.glob("/dev/dri/renderD*"))


def readable_paths(blender: str, assets_dir: str = "") -> list[Path]:
    """What Blender reads: its install, this package's Blender side, the MPFB extension and its data, the assets."""
    program = Path(blender).resolve()
    found = [program.parent.parent, MAIN.parent.parent]
    config = Path.home() / ".config" / "blender"
    for version in sorted(config.glob("[0-9]*.[0-9]*")) if config.is_dir() else []:
        found += [version / "extensions" / "user_default" / "mpfb",
                  version / "extensions" / ".user" / "user_default" / "mpfb" / "data"]
    if assets_dir:
        found.append(Path(os.path.expanduser(assets_dir)))
    return [path for path in found if path.exists()]


def user_library(plan_path: Path) -> list[Path]:
    """
    The folders a plan names for Blender to read: the person's downloaded assets (library_dir, set when the scene
    uses one) and the objects built by code the model wrote (snippets_dir, object_build.py's cache). Read-only.
    """
    try:
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
        folders = [str(plan.get(name) or "") for name in ("library_dir", "snippets_dir")]
    except (OSError, ValueError, AttributeError):
        return []
    paths = [Path(os.path.expanduser(folder)) for folder in folders if folder]
    return [path for path in paths if path.is_dir()]


def job_environment(cache_dir: Path) -> dict[str, str]:
    """The variables of a job: no bytecode files, Blender's and the driver's shader caches kept between jobs."""
    return {"PYTHONDONTWRITEBYTECODE": "1", "XDG_CACHE_HOME": str(cache_dir),
            "__GL_SHADER_DISK_CACHE_PATH": str(cache_dir / "nvidia"), "__GL_SHADER_DISK_CACHE_SKIP_CLEANUP": "1"}


async def run_command(command: list[str], cwd: Path, timeout_s: float, env: dict[str, str],
                      on_event: Callable[[dict], None] | None = None, runner: Any = None,
                      frame_check: Callable[[int], str] | None = None,
                      pace_check: Callable[[list[float], int], str] | None = None,
                      pacer: Callable[[dict], str] | None = None) -> BlenderRun:
    """
    The command with its progress parsed as it comes. `runner(command, on_output) -> (code, output, timed_out)`
    runs it (the sandbox in run_blender); without one it runs as a plain process group (tests).
    frame_check(frame) -> reason ("" = fine) looks at each rendered frame in a thread: a reason stops the job at once
    (the process group ends as on a Stop) and the run fails with {"event": "error", "kind": "gpu_memory"}.
    pace_check(frame seconds so far, frames left) -> reason ("" = fine), on every frame: a reason stops the job the
    same way, with {"event": "error", "kind": "too_slow"} (render_budget.too_slow: it would not finish in time).
    pacer(event) -> reason ("" = fine), on every event (pacing.Pacer: the probe's plan, the watch): a reason stops
    the job the same way (even the cheapest plan cannot finish the video asked).
    """
    import asyncio
    import time

    me = asyncio.current_task()
    stopped: list[dict] = []
    checks: set[asyncio.Task] = set()

    async def check(frame: int) -> None:
        reason = await asyncio.to_thread(frame_check, frame)
        if reason and not stopped:
            stopped.append({"event": "error", "kind": "gpu_memory", "frame": frame, "message": reason})
            me.cancel()

    paced: list[float] = []

    def watch(event: dict) -> None:
        if on_event is not None:
            on_event(event)
        if pacer is not None and not stopped:
            reason = pacer(event)
            if reason:
                stopped.append({"event": "error", "kind": "too_slow", "frame": int(event.get("frame") or 0),
                                "message": f"stopped early, it would not finish in time: {reason}"})
                me.cancel()
                return
        if pace_check is not None and event.get("event") == "frame" and not stopped:
            paced.append(float(event.get("seconds") or 0.0))
            left = int(event.get("of") or 0) - int(event.get("done") or 0)
            reason = pace_check(list(paced), left)
            if reason:
                stopped.append({"event": "error", "kind": "too_slow", "frame": int(event.get("frame") or 0),
                                "message": f"stopped early, it would not finish in time: {reason}"})
                me.cancel()
                return
        if frame_check is not None and event.get("event") == "frame" and not stopped:
            task = asyncio.get_running_loop().create_task(check(int(event.get("frame") or 0)))
            checks.add(task)
            task.add_done_callback(checks.discard)

    reader = ProgressReader(watch)
    began = time.monotonic()
    try:
        if runner is None:
            from engine.sandbox.core.process import run_process

            code, output = await run_process(command, cwd, timeout_s, extra_env=env, on_output=reader.feed)
            timed_out = code == -1 and output.startswith("Timed out")
        else:
            code, output, timed_out = await runner(command, reader.feed)
        if checks:
            await asyncio.gather(*list(checks), return_exceptions=True)      # the last frames' checks
    except asyncio.CancelledError:
        if not stopped:
            raise                                       # a Stop: the process group is already ended
        me.uncancel()
        code, output, timed_out = 3, "", False
    finally:
        for task in list(checks):
            task.cancel()
    reader.feed(b"\n")                                      # a last line without its newline
    events = reader.events + stopped
    return BlenderRun(code if not stopped else 3, events, output[-OUTPUT_TAIL:], round(time.monotonic() - began, 2),
                      timed_out)


async def run_blender(context: Any, blender: str, plan_path: Path, job_dir: Path, *, timeout_s: float, gpu: bool,
                      cache_dir: Path, assets_dir: str = "", on_event: Callable[[dict], None] | None = None,
                      pace_check: Callable[[list[float], int], str] | None = None,
                      pacer: Callable[[dict], str] | None = None, script: Path = MAIN) -> BlenderRun:
    """One job in the task sandbox (see the module docstring); script: object_job.py for a generated object."""
    from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed
    from engine.sandbox.core.exits import EXIT_TIMEOUT

    cache_dir.mkdir(parents=True, exist_ok=True)
    env = job_environment(cache_dir)
    readable = readable_paths(blender, assets_dir) + user_library(plan_path)
    sandbox = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable,
                       writable=[job_dir, cache_dir], cwd=job_dir, network=False, gpu=gpu, include_project=False,
                       timeout_s=timeout_s)

    async def sandboxed(command: list[str], on_output: Callable[[bytes], None]):
        run = await run_sandboxed(sandbox, command, job_dir, timeout_s, extra_env=env, workspace=context.workspace,
                                  label=f"blender scene {plan_path.parent.name}", on_output=on_output)
        timed_out = run.exit_reason == EXIT_TIMEOUT or (run.code == -1 and run.output.startswith("Timed out"))
        return run.code, run.output, timed_out

    from engine.formats.scene3d.render import black_frame, drop_frames_from

    frames = job_dir / "frames"
    run = await run_command(blender_command(blender, plan_path, script), job_dir, timeout_s, env, on_event, sandboxed,
                            frame_check=(lambda frame: black_frame(frames, frame)) if gpu else None,
                            pace_check=pace_check, pacer=pacer)
    if run.gpu_memory:
        bad = next(e for e in run.events if e.get("kind") == "gpu_memory")
        drop_frames_from(frames, int(bad.get("frame") or 0))         # a resume never keeps a black frame
    return run
