"""
The time budget of one create_3d_scene call (engine/formats/scene3d/render_budget.py does the arithmetic, pacing.py
the probe and the watch): how long the call has, the plan fitted to it, the pace followed during the render, and the
machine's measured speed kept between renders, per kind of scene.

    call_seconds(tool, arguments, context, settings) -> float     the call's ceiling less RESERVE_S
    scene_kind(spec) -> str                                          "forest+lake+mountains", "room", "beach+people"
    Budget(deadline, factors, path, kinds)                           one call's clock and the speed factors
        .left() -> float                                             seconds still left
        .fitted(spec, plan, planned, can_eevee, done) -> Fitted      the plan that finishes in time, or fits False
        .pacer(job_dir, top, setup, can_eevee) -> Pacer              the probe and the watch of one Blender run
        .pace(setup) -> callable                                     the early-abort check (runs without a pacer)
        .learn(setup, frame_seconds, factor)                         a render's real speed saved (scene3d_speed.json)
        .learn_build(seconds)                                        a scene's real build time saved, per kind
    frames_on_disk(frames_dir) -> int                                the whole frames from 1 on (a partial video)

The call's ceiling is the agent loop's own (agent.tool_call_ceiling_s through call_ceiling.ceiling_for, 600 s by
default): a render that cannot finish in it was killed with nothing for the person (live 2026-12-17). Without a
ceiling (0 = off) the Blender limit scene3d.timeout_s is the budget.

The speed file (version 2, still read by version 1, which reads only "factors"): {"factors": {"eevee/GPU": 1.3},
"kinds": {"forest+lake|eevee/GPU|standard": 3.1}, "fixed": {"forest+lake|eevee/GPU|standard": 1.8}, "build":
{"forest+lake": 31.0}}: the measured seconds a frame over the cost model, per engine and device and per kind of scene,
engine, device and quality (a landscape with 3000 grass clumps is not a room), the scene's own seconds a frame that no
smaller render removes (pacing.py), and the seconds a kind of scene takes to build (Blender started, the forest's
trees imported: a landscape takes 25-30 s, a room 8). The estimate takes the kind's factor when there is one, else
the engine's; this call's own measurement wins over both.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from engine.formats.scene3d import render_budget as budgets
from engine.formats.scene3d.pacing import Pacer
from engine.formats.scene3d.render_budget import Fit, Setup

logger = logging.getLogger(__name__)

BLENDER_START_S = 2.0          # Blender's start before its own build clock (the "built" event's seconds)
RESERVE_S = 30.0               # the language models unloaded, the answer written: never spent on the render
SPEED_FILE = "scene3d_speed.json"
SPEED_VERSION = 2
KEYS = ("eevee/GPU", "cycles/GPU", "cycles/CPU")


def call_seconds(tool: Any, arguments: dict, context: Any, settings: Any) -> float:
    """The seconds this call may spend on Blender and the encoding (see the module docstring)."""
    from engine.agents.loop.call_ceiling import ceiling_for

    app = getattr(getattr(context, "services", None), "settings", None)
    ceiling = ceiling_for(tool, arguments, getattr(app, "agent", None))
    blender = float(getattr(settings, "timeout_s", 1800) or 1800)
    if ceiling is None:
        return blender
    return max(0.0, min(float(ceiling) - RESERVE_S, blender))


def speed_path(context: Any) -> Path:
    app = getattr(getattr(context, "services", None), "settings", None)
    folder = getattr(getattr(app, "paths", None), "data_dir", None) or context.workspace
    return Path(folder) / SPEED_FILE


def _numbers(table) -> dict:
    return {str(k): float(v) for k, v in (table or {}).items() if isinstance(v, (int, float))} \
        if isinstance(table, dict) else {}


def load_speeds(path: Path) -> tuple[dict, dict, dict, dict]:
    """({"engine/device": factor}, {"kind|engine/device|quality": factor}, {"kind|engine/device|quality": fixed s},
    {"kind": build s}) of the last renders ({} when none)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}, {}, {}
    if not isinstance(data, dict):
        return {}, {}, {}, {}
    return (_numbers(data.get("factors")), _numbers(data.get("kinds")), _numbers(data.get("fixed")),
            _numbers(data.get("build")))


def load_factors(path: Path) -> dict:
    """{"engine/device": factor} of the last renders; {} when there is none (the model's own numbers)."""
    return load_speeds(path)[0]


def scene_kind(spec: Any) -> str:
    """The kind of a scene for its learned speed: the setting, its landscape features, people ("forest+lake")."""
    environment = getattr(spec, "environment", None)
    kind = str(getattr(environment, "kind", "") or "")
    parts = [kind] + [f for f in getattr(environment, "features", ()) or () if f != kind]
    if getattr(getattr(spec, "actors", None), "groups", None):
        parts.append("people")
    return "+".join(part for part in parts if part)


def frames_on_disk(frames_dir: Path) -> int:
    """How many whole frames from frame 1 on are in the folder (the consecutive run a partial video can use)."""
    count = 0
    while (frames_dir / f"frame_{count + 1:04d}.png").is_file():
        count += 1
    return count


@dataclass
class Fitted:
    spec: Any
    plan: dict
    setup: Setup
    fit: Fit

    @property
    def notes(self) -> list[str]:
        return list(self.fit.notes)


def setup_of(spec: Any, plan: dict, done: int = 0) -> Setup:
    """The render setup of a plan (engine, samples, size, length) for the cost model."""
    from engine.formats.scene3d.engine_choice import transmissive
    from engine.formats.scene3d.spec import LANDSCAPES

    render = plan.get("render") or {}
    engine, device = str(render.get("engine") or "eevee"), str(render.get("device") or "GPU")
    samples = int(render.get("samples") or budgets.default_samples(engine, device, spec.quality))
    return Setup(engine=engine, device=device, quality=spec.quality, resolution=spec.resolution, samples=samples,
                 seconds=float(spec.seconds), fps=int(spec.fps), transmissive=transmissive(plan.get("steps") or []),
                 people=bool(spec.actors.groups), done=done,
                 build_s=budgets.build_seconds(str(getattr(spec.environment, "kind", "")) in LANDSCAPES,
                                               bool(spec.actors.groups)))


def applied(fit: Fit, spec: Any, plan: dict, planned: Callable) -> tuple[Any, dict]:
    """(spec, plan) as the fit says: a new plan when the engine, size or length changed; the samples set."""
    from engine.formats.scene3d.plan import plan_hash

    chosen = fit.setup
    render = plan.get("render") or {}
    if chosen.seconds != spec.seconds or chosen.resolution != spec.resolution:
        spec = dataclasses.replace(spec, seconds=chosen.seconds, resolution=chosen.resolution)
        plan, _ = planned(spec, chosen.engine, chosen.device)
    elif (chosen.engine, chosen.device) != (render.get("engine"), render.get("device")):
        plan, _ = planned(spec, chosen.engine, chosen.device)
    render = dict(plan["render"])
    if chosen.samples != budgets.default_samples(chosen.engine, chosen.device, chosen.quality):
        render["samples"] = chosen.samples
    for key, value, usual in (("scale", chosen.scale, 100), ("step", chosen.step, 1), ("denoise", chosen.denoise, "")):
        if value != usual:
            render[key] = value
    if render != plan["render"]:
        plan = dict(plan, render=render)
        plan["hash"] = plan_hash(plan)
    return spec, plan


class Budget:
    """One call's clock (a monotonic deadline) and the machine's speed factors (per engine, per kind of scene)."""

    def __init__(self, deadline: float, factors: dict | None = None, path: Path | None = None,
                 kinds: dict | None = None, kind: str = "", fixed: dict | None = None, build: dict | None = None):
        self.deadline = deadline
        self.factors = dict(factors or {})
        self.kinds = dict(kinds or {})
        self.fixed = dict(fixed or {})
        self.build = dict(build or {})
        self.kind = kind
        self.now: dict = {}                                 # this call's own measurement, per engine and device
        self.path = path

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def factors_for(self, quality: str) -> dict:
        """The factors an estimate uses: this call's measurement, else the kind's, else the engine's."""
        out = dict(self.factors)
        for key in KEYS:
            learned = self.kinds.get(f"{self.kind}|{key}|{quality}")
            if learned is not None:
                out[key] = learned
        out.update(self.now)
        return out

    def fixed_for(self, quality: str) -> dict:
        """The scene's own seconds a frame per engine and device, learned for this kind of scene ({} when none)."""
        return {key: self.fixed[f"{self.kind}|{key}|{quality}"] for key in KEYS
                if f"{self.kind}|{key}|{quality}" in self.fixed}

    def fitted(self, spec: Any, plan: dict, planned: Callable, can_eevee: bool = True, done: int = 0) -> Fitted:
        """The plan degraded until it finishes in the time left (render_budget.fit); .fit.fits False if none does."""
        setup = setup_of(spec, plan, done)
        if self.kind in self.build:                         # this kind's build as measured, not the model's
            setup = dataclasses.replace(setup, build_s=self.build[self.kind])
        fit = budgets.fit(setup, self.left(), self.factors_for(setup.quality), can_eevee=can_eevee)
        if fit.fits and fit.setup != setup:
            spec, plan = applied(fit, spec, plan, planned)
        return Fitted(spec, plan, fit.setup, fit)

    def pacer(self, job_dir: Path, top: Setup, setup: Setup, can_eevee: bool = True) -> Pacer:
        """The probe and the watch of one run (pacing.Pacer): the time it has is what is left less the encoding."""
        encode = budgets.encode_seconds(setup)
        return Pacer(Path(job_dir), top, setup, lambda: self.left() - encode, can_eevee,
                     fixed=self.fixed_for(setup.quality))

    def pace(self, setup: Setup) -> Callable[[list[float], int], str]:
        """The early-abort check of a render (runner.run_command pace_check): the encoding's time kept aside."""
        expected = budgets.frame_seconds(setup, budgets._factor(self.factors_for(setup.quality), setup.key))
        encode = budgets.encode_seconds(setup)

        def check(seconds: list[float], frames_left: int) -> str:
            return budgets.too_slow(seconds, frames_left, self.left() - encode, expected)

        return check

    def blender_seconds(self, setup: Setup) -> float:
        """The Blender run's own time limit: what is left less the encoding (at least a few seconds)."""
        return max(5.0, self.left() - budgets.encode_seconds(setup))

    def learn(self, setup: Setup, seconds: list[float], measured: dict | None = None, fixed: dict | None = None) -> None:
        """
        A render's real speed folded into the factors (per engine and per kind of scene) and saved (atomic; a
        failure only logged). measured: {"engine/device": speed over the model} (pacing.Pacer.factors, a run whose
        plan changed); without it, from the frame times of one setup (render_budget.calibrated). fixed: the scene's
        own seconds a frame the run measured (pacing.Pacer.measured_fixed), kept per kind.
        """
        if self.kind:
            for key, value in (fixed or {}).items():
                name = f"{self.kind}|{key}|{setup.quality}"
                old = self.fixed.get(name)
                self.fixed[name] = round(value if old is None else (old + value) / 2, 3)
        if not measured:
            measured = {key: value for key, value in budgets.calibrated({}, setup, seconds).items()}
        if not measured:
            return
        weight, low, high = budgets.CALIBRATION_WEIGHT, *budgets.FACTOR_RANGE
        for key in KEYS:            # the same load on the same device, for this call's fallback (never saved)
            same = [value for name, value in measured.items() if name.split("/")[1] == key.split("/")[1]]
            if same and key not in measured:
                self.now[key] = min(high, max(low, max(same)))
        for key, value in measured.items():
            value = min(high, max(low, float(value)))
            self.now[key] = value
            kind = f"{self.kind}|{key}|{setup.quality}"
            for table, name in ((self.factors, key), (self.kinds if self.kind else None, kind)):
                if table is not None:
                    old = table.get(name)
                    table[name] = round(value if old is None else (1 - weight) * old + weight * value, 3)
        self._save()

    def learn_build(self, seconds: float) -> None:
        """A scene's real build (the "built" event's seconds and Blender's start) kept for its kind, half old, half
        new, and saved."""
        if not self.kind or seconds <= 0:
            return
        seconds += BLENDER_START_S
        old = self.build.get(self.kind)
        self.build[self.kind] = round(seconds if old is None else (old + seconds) / 2, 1)
        self._save()

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"version": SPEED_VERSION, "factors": self.factors, "kinds": self.kinds,
                                             "fixed": self.fixed, "build": self.build}, sort_keys=True, indent=1), encoding="utf-8")
            temporary.replace(self.path)
        except OSError as error:
            logger.warning("scene3d: the render speed could not be saved (%s)", error)
