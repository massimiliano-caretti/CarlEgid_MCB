"""
The time budget of one create_3d_scene call (engine/formats/scene3d/render_budget.py does the arithmetic): how long
the call has, the plan fitted to it, the pace watch during the render, and the machine's measured speed kept
between renders.

    call_seconds(tool, arguments, context, settings) -> float     the call's ceiling less RESERVE_S
    Budget(deadline, factors, path)                                  one call's clock and the speed factors
        .left() -> float                                             seconds still left
        .fitted(spec, plan, planned, can_eevee, done) -> Fitted      the plan that finishes in time, or fits False
        .pace(setup) -> callable                                     the early-abort check for runner.run_command
        .learn(setup, frame_seconds)                                 a render's real speed saved (scene3d_speed.json)
    frames_on_disk(frames_dir) -> int                                the whole frames from 1 on (a partial video)

The call's ceiling is the agent loop's own (agent.tool_call_ceiling_s through call_ceiling.ceiling_for, 600 s by
default): a render that cannot finish in it was killed with nothing for the person (live 2026-12-17). Without a
ceiling (0 = off) the Blender limit scene3d.timeout_s is the budget.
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
from engine.formats.scene3d.render_budget import Fit, Setup

logger = logging.getLogger(__name__)

RESERVE_S = 30.0               # the language models unloaded, the answer written: never spent on the render
SPEED_FILE = "scene3d_speed.json"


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


def load_factors(path: Path) -> dict:
    """{"engine/device": factor} of the last renders; {} when there is none (the model's own numbers)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    factors = data.get("factors") if isinstance(data, dict) else None
    return {str(k): float(v) for k, v in (factors or {}).items() if isinstance(v, (int, float))}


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

    render = plan.get("render") or {}
    engine, device = str(render.get("engine") or "eevee"), str(render.get("device") or "GPU")
    samples = int(render.get("samples") or budgets.default_samples(engine, device, spec.quality))
    return Setup(engine=engine, device=device, quality=spec.quality, resolution=spec.resolution, samples=samples,
                 seconds=float(spec.seconds), fps=int(spec.fps), transmissive=transmissive(plan.get("steps") or []),
                 people=bool(spec.actors.groups), done=done)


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
    if chosen.samples != budgets.default_samples(chosen.engine, chosen.device, chosen.quality):
        plan = dict(plan, render=dict(plan["render"], samples=chosen.samples))
        plan["hash"] = plan_hash(plan)
    return spec, plan


class Budget:
    """One call's clock (a monotonic deadline) and the machine's speed factors."""

    def __init__(self, deadline: float, factors: dict | None = None, path: Path | None = None):
        self.deadline = deadline
        self.factors = dict(factors or {})
        self.path = path

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def fitted(self, spec: Any, plan: dict, planned: Callable, can_eevee: bool = True, done: int = 0) -> Fitted:
        """The plan degraded until it finishes in the time left (render_budget.fit); .fit.fits False if none does."""
        setup = setup_of(spec, plan, done)
        fit = budgets.fit(setup, self.left(), self.factors, can_eevee=can_eevee)
        if fit.fits and fit.setup != setup:
            spec, plan = applied(fit, spec, plan, planned)
        return Fitted(spec, plan, fit.setup, fit)

    def pace(self, setup: Setup) -> Callable[[list[float], int], str]:
        """The early-abort check of a render (runner.run_command pace_check): the encoding's time kept aside."""
        expected = budgets.frame_seconds(setup, budgets._factor(self.factors, setup.key))
        encode = budgets.encode_seconds(setup)

        def check(seconds: list[float], frames_left: int) -> str:
            return budgets.too_slow(seconds, frames_left, self.left() - encode, expected)

        return check

    def blender_seconds(self, setup: Setup) -> float:
        """The Blender run's own time limit: what is left less the encoding (at least a few seconds)."""
        return max(5.0, self.left() - budgets.encode_seconds(setup))

    def learn(self, setup: Setup, seconds: list[float]) -> None:
        """A render's real speed folded into the factors and saved (atomic; a failure only logged)."""
        factors = budgets.calibrated(self.factors, setup, seconds)
        if factors == self.factors:
            return
        self.factors = factors
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"version": 1, "factors": factors}, sort_keys=True, indent=1),
                                 encoding="utf-8")
            temporary.replace(self.path)
        except OSError as error:
            logger.warning("scene3d: the render speed could not be saved (%s)", error)
