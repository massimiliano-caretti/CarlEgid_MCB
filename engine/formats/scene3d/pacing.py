"""
The render's pace, measured and followed (pure Python but for the control file). Live 2026-12-17, the owner's horse
request on a loaded machine: four renders were stopped after their first frames ("rendering at 6.4 s a frame
(estimated 0.5 s) ... No video was saved") and the person got nothing. The estimate before Blender starts is a
guess; the first frames are a measurement. So:

1. **The probe.** Blender builds the scene, renders the first PROBE_FRAMES frames at the planned settings (frames of
   the video, not thrown away), says so (`probe`) and waits for the plan (`control.json`, at most a few seconds).
   `after_probe` prices every setup of the ladder (render_budget.ladder, from the best the call may have) as the
   measured seconds a frame times the cost model's ratio, and picks the first that fits the time left with SAFETY to
   spare: the asked one when it fits (better than the estimate allowed, too), else fewer samples, a smaller render
   scaled up on encode, the faster denoiser, EEVEE instead of Cycles, on twos. A smaller render or another engine
   renders the probe frames again (no picture differs from the next); fewer samples keep them.
2. **The watch.** Every frame after it: when the frames left at the pace of the last ones (under the plan in force)
   would not finish, `while_rendering` makes the rest cheaper in the order that changes the look least (samples,
   denoiser, a smaller render scaled up on encode, on twos) and Blender applies it at its next chunk (a few seconds).
   The frames already made are kept.
3. **Only when even the cheapest cannot finish**: after the probe, the render stops (a reason for the runner) and
   the caller makes the whole video shorter with an honest note; while rendering it never stops (every frame made is
   kept) and the frames made by the time limit are delivered as a shorter video, said so.

    predict(new, ref, pace_s, fixed_s) -> float        a frame's seconds under another setup, from a measured pace
    after_probe(top, probe, pace_s, done, left_s, can_eevee, fixed) -> Decision
    while_rendering(current, pace_s, frames_left, left_s, fixed=fixed) -> Decision | None
    Pacer(job_dir, top, setup, left, can_eevee, fixed) the engine's side of one Blender run (runner's `pacer`)

**The scene's own cost.** The cost model scales a frame with its pixels and samples. A landscape also costs a
fixed time a frame that neither removes (measured 2026-12-17, the horse's forest, lake and mountains, EEVEE on a
free RTX 3070 Laptop: 1.84 s a frame at 960x540, 1.83 at 640x360): there only twos help. `fixed` (seconds a frame,
per engine and device) is learned per kind of scene (scene3d_budget) and measured by the Pacer itself from two plans
of one engine (pace = fixed + k x model); `predict` keeps it, and the ladder then skips the steps that would cost
the picture and save nothing.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from engine.formats.scene3d.render_budget import (FIRST_FRAME_S, PACE_FRAMES, SAFETY, Setup, changes, cheaper,
                                                  eevee_of, frame_seconds, ladder, STEP)

PROBE_FRAMES = 3                 # rendered before the plan is chosen: the first (shaders) and two timed frames
WAIT_S = 5.0                     # Blender waits at most this long for the plan after the probe
CHUNK_S = 8.0                    # Blender renders in chunks of about this many seconds, a new plan between two
CHUNK_OVERHEAD_S = 0.05          # one chunk's own cost (measured 0.01-0.02 s, EEVEE and Cycles, Blender 5.3)
RUN_SAFETY = 1.05                # the watch re-plans when the rest at the current pace would not fit with this
CONTROL = "control.json"


@dataclass(frozen=True)
class Decision:
    setup: Setup
    fits: bool = True
    redo: bool = False           # the probe frames are rendered again (another scale or engine)
    needed_s: float = 0.0        # the chosen (or the cheapest) setup's time for the frames left


def ratio(new: Setup, old: Setup) -> float:
    """How much longer a frame of `new` takes than one of `old` (the cost model; the measured pace times it)."""
    base = frame_seconds(old, 1.0)
    return frame_seconds(new, 1.0) / base if base > 0 else 1.0


def _chunks(pace_s: float, frames: int) -> float:
    return math.ceil(frames / max(1, chunk_frames(pace_s))) * CHUNK_OVERHEAD_S


def chunk_frames(pace_s: float) -> int:
    """How many frames Blender renders between two looks at the plan (about CHUNK_S seconds, 1 to 48)."""
    return max(1, min(48, int(round(CHUNK_S / max(0.01, pace_s)))))


def predict(new: Setup, ref: Setup, pace_s: float, fixed_s: float = 0.0) -> float:
    """
    A frame's seconds under `new` from the pace measured under `ref` (same engine): the scene's own share (fixed_s,
    at most the pace) stays, the rest scales with the cost model. Another engine: the measured pace scaled
    by the model, never under that engine's own fixed_s.
    """
    if new.key != ref.key:
        return max(fixed_s, pace_s * ratio(new, ref))
    fixed = max(0.0, min(fixed_s, pace_s))
    return fixed + (pace_s - fixed) * ratio(new, ref)


def after_probe(top: Setup, probe: Setup, pace_s: float, done: int, left_s: float, can_eevee: bool = True,
                probe_frames: int = PROBE_FRAMES, fixed: dict | None = None) -> Decision:
    """
    The plan after the probe (module docstring, 1): top is the best setup the call may have (the asked quality, on
    the engine the plan chose), probe the setup the probe frames were rendered with, pace_s their measured seconds
    a frame (not the first), done the frames of the video already made (the probe's included), left_s the seconds
    left for rendering (the encoding kept aside), fixed the scene's own seconds a frame per engine (learned).
    """
    fixed = fixed or {}
    candidates = [top] + ladder(top, can_eevee and probe.key == "cycles/GPU")
    best = None
    for setup in candidates:
        redo = setup.scale != probe.scale or setup.engine != probe.engine
        kept = done - (probe_frames if redo else 0)
        frames = math.ceil(max(0, top.frames - kept) / max(1, setup.step))
        warm = FIRST_FRAME_S.get(setup.key, 1.0) if setup.engine != probe.engine else 0.0
        frame = predict(setup, probe, pace_s, fixed.get(setup.key, 0.0))
        needed = warm + frame * frames + _chunks(frame, frames)
        best = Decision(setup, needed * SAFETY <= left_s, redo, round(needed, 1))
        if best.fits:
            return best
    return best if best is not None else Decision(top, False)


def while_rendering(current: Setup, pace_s: float, frames_left: int, left_s: float, chunk: int = 0,
                    fixed: float = 0.0) -> Decision | None:
    """
    None while the frames left (video frames, the skipped ones of twos included) at pace_s fit in left_s; else the
    first cheaper setup that fits (samples, denoiser, scale, on twos: module docstring, 2), or the cheapest with fits
    False. chunk: frames Blender still renders under the current plan before it reads a new one; fixed: the
    scene's own seconds a frame on this engine (predict).
    """
    to_render = math.ceil(frames_left / max(1, current.step))
    if pace_s * to_render * RUN_SAFETY <= left_s:
        return None
    chunk = min(to_render, chunk or chunk_frames(pace_s))
    rest_s = left_s - pace_s * chunk
    rest = max(0, frames_left - chunk * current.step)
    rungs = cheaper(current, ("samples", "denoise", "scale"))
    last = rungs[-1] if rungs else current
    if current.step < STEP:
        rungs += [dataclasses.replace(rung, step=STEP) for rung in [current] + cheaper(current, ("samples",
                                                                                                "denoise", "scale"))]
    decision = None
    for setup in rungs:
        frame = predict(setup, current, pace_s, fixed)
        frames = math.ceil(rest / max(1, setup.step))
        needed = frame * frames + _chunks(frame, frames)
        decision = Decision(setup, needed * SAFETY <= rest_s, False, round(needed + pace_s * chunk, 1))
        if decision.fits:
            return decision
    if decision is None:                                     # nothing cheaper exists
        needed = pace_s * to_render
        return Decision(last, False, False, round(needed, 1))
    return decision


def describe(setup: Setup) -> str:
    """'EEVEE 1280x720 16 samples' (rendered size; scaled up and twos said)."""
    name = "EEVEE" if setup.engine == "eevee" else f"Cycles {setup.device}"
    text = f"{name} {setup.rendered[0]}x{setup.rendered[1]} {setup.samples} samples"
    if setup.scale < 100:
        text += f" scaled up to {setup.size[0]}x{setup.size[1]}"
    if setup.denoise == "fast":
        text += ", fast denoiser"
    if setup.step > 1:
        text += ", on twos"
    return text


def _load() -> tuple:
    """(the one-minute load average, the CPU threads): how busy the machine was when the probe was priced."""
    try:
        return round(os.getloadavg()[0], 1), os.cpu_count() or 1
    except (OSError, AttributeError):
        return ()


@dataclass
class Pacer:
    """
    The engine's side of one Blender run: called with every progress event (runner.run_command's `pacer`), it
    writes the plan Blender follows (control.json, atomically) after the probe and whenever the pace drops, and
    returns a reason to stop only when even the cheapest plan cannot finish. top: the best setup the call may have;
    setup: the plan's own; left(): the seconds left for rendering (the encoding kept aside).
    """

    job_dir: Path
    top: Setup
    setup: Setup
    left: Callable[[], float]
    can_eevee: bool = True
    fixed: dict = field(default_factory=dict)               # the scene's own seconds a frame, per engine (learned)
    probe_frames: int = PROBE_FRAMES
    seq: int = 0
    settings: dict = field(default_factory=dict)            # control seq -> its Setup
    timed: list = field(default_factory=list)               # (seq, seconds) of the frames after a warm-up
    probe_s: float = 0.0
    chosen: Setup | None = None
    replans: int = 0
    notes: list = field(default_factory=list)
    done: int = 0
    late: str = ""                                          # why the rest could not fit (said with a shorter video)
    load: tuple = ()                                        # (load average, CPU threads) when the probe was priced

    def __post_init__(self) -> None:
        self.settings[0] = self.setup

    def plan_fields(self) -> dict:
        """What the plan tells Blender (plan["pace"]): the probe's frames and how long to wait for the plan."""
        return {"probe": self.probe_frames, "wait_s": WAIT_S, "chunk_s": CHUNK_S}

    def __call__(self, event: dict) -> str:
        kind = event.get("event")
        if kind == "frame":
            self.done = int(event.get("done") or self.done)
            if not event.get("first"):
                self.timed.append((int(event.get("ctl") or 0), float(event.get("seconds") or 0.0)))
            if self.chosen is not None:
                return self._watch(event)
            return ""
        if kind == "probe":
            return self._after_probe(event)
        return ""

    @property
    def current(self) -> Setup:
        return self.settings[self.seq]

    def _pace(self, seq: int, last: int = 5) -> float | None:
        mine = [seconds for tag, seconds in self.timed if tag == seq]
        return statistics.median(mine[-last:]) if mine else None

    def _write(self, setup: Setup, redo: bool = False) -> None:
        self.seq += 1
        self.settings[self.seq] = setup
        control = {"seq": self.seq, "engine": setup.engine, "samples": setup.samples, "scale": setup.scale,
                   "step": setup.step, "denoise": setup.denoise, "redo": redo}
        path = Path(self.job_dir) / CONTROL
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(control), encoding="utf-8")
        temporary.replace(path)

    def _after_probe(self, event: dict) -> str:
        pace = self._pace(0)
        if pace is None:                                     # only the first frame: its time (shaders and all)
            pace = float(event.get("first_s") or 0.0) or frame_seconds(self.setup)
        self.probe_s = pace
        self.load = _load()
        self.done = int(event.get("done") or self.done)
        top = self.top if self.top.engine == self.setup.engine else eevee_of(self.top)
        decision = after_probe(top, self.setup, pace, self.done, self.left(), self.can_eevee,
                               int(event.get("frames") or self.probe_frames), self.fixed)
        self.chosen = decision.setup
        self._write(decision.setup, decision.redo)
        if decision.redo:
            self.done -= int(event.get("frames") or self.probe_frames)
        self.notes = changes(self.top, decision.setup)
        if not decision.fits:
            return (f"measured {pace:.1f} s a frame on the first frames: even the cheapest plan ({describe(decision.setup)}) "
                    f"needs about {decision.needed_s:.0f} s and {max(0.0, self.left()):.0f} s are left")
        return ""

    def _watch(self, event: dict) -> str:
        pace = self._pace(self.seq)
        mine = sum(1 for tag, _seconds in self.timed if tag == self.seq)
        if pace is None or mine < PACE_FRAMES:
            return ""
        frames_left = max(0, self.top.frames - self.done)
        if not frames_left:
            return ""
        self.fixed.update(self.measured_fixed())
        decision = while_rendering(self.current, pace, frames_left, self.left(),
                                   fixed=self.fixed.get(self.current.key, 0.0))
        if decision is None:
            return ""
        if decision.setup != self.current:
            self.replans += 1
            self.chosen = decision.setup
            self._write(decision.setup)
            self.notes = changes(self.top, decision.setup)
        if not decision.fits and not self.late:              # never stopped: every frame made is kept
            self.late = (f"rendering at {pace:.1f} s a frame, even the cheapest plan needs about "
                         f"{decision.needed_s:.0f} s for the {frames_left} frames left and "
                         f"{max(0.0, self.left()):.0f} s were left")
        return ""

    def measured_fixed(self) -> dict:
        """
        The scene's own seconds a frame per engine, from two plans of that engine with different costs (at least
        PACE_FRAMES frames each): pace = fixed + k x model through the cheapest and the dearest; a cheaper plan that
        was no faster means all of it is the scene's ({} until measured).
        """
        paces: dict[str, list[tuple[float, float]]] = {}
        for seq, setup in self.settings.items():
            mine = [seconds for tag, seconds in self.timed if tag == seq]
            if len(mine) >= PACE_FRAMES:
                paces.setdefault(setup.key, []).append((frame_seconds(setup), statistics.median(mine[-5:])))
        out = {}
        for key, points in paces.items():
            (low_m, low_p), (high_m, high_p) = min(points), max(points)
            if high_m - low_m < 0.05 * high_m:
                continue                                     # the same cost (twos only): nothing to learn
            k = (high_p - low_p) / (high_m - low_m)
            fixed = low_p - max(0.0, k) * low_m
            out[key] = round(max(0.0, min(fixed, low_p, high_p)), 3)
        return out

    def factors(self) -> dict:
        """The measured speed over the cost model per engine and device ({"eevee/GPU": 3.1}): the median over the
        timed frames, each by the plan it was made with (a run may change engine after its probe)."""
        ratios: dict[str, list[float]] = {}
        for tag, seconds in self.timed:
            setup = self.settings.get(tag)
            model = frame_seconds(setup) if setup is not None else 0.0
            if model > 0:
                ratios.setdefault(setup.key, []).append(seconds / model)
        return {key: statistics.median(values) for key, values in ratios.items()}

    def line(self) -> str:
        """One short line for the answer: the probe's pace and the plan it chose."""
        if self.chosen is None:
            return ""
        text = f"Pacing: probe {self.probe_s:.2f} s a frame ({describe(self.setup)}); plan {describe(self.chosen)}"
        if self.replans:
            text += f"; made cheaper {self.replans} time{'s' if self.replans > 1 else ''} while rendering"
        return text + "."
