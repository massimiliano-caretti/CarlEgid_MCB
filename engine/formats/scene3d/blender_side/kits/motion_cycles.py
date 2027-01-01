"""
Where the gait loops come from, and the pipeline that fits one to a body and a pace (pure Python).

Source, in order of preference:
  1. the Quaternius Universal Animation Library (CC0), downloaded by scripts/install/fetch_3d_assets.py into
     <assets_dir>/quaternius/universal_animation_library/ and checked here against the pinned SHA-256 (a file that
     does not match is refused: the procedural loop is used and the notes say why);
  2. the procedural loop (motion_procedural), always available.

The fitted loops are cached per process by (body, kind, pace): a crowd of 30 built from 4 bodies fits 4 loops.
"""

from __future__ import annotations

import hashlib
import json
import os

from .motion_footlock import clear_ground, limit_crouch, lock_feet
from .motion_gait import (CROUCH_LIMIT, STRIDE_LIMITS, GaitReport, analyse, damp_bounce, detect_contacts, ground_solve,
                          interval_rates, pace, scale_stride, warp)
from .motion_gltf import Rig, read_glb
from .motion_procedural import procedural_cycle
from .motion_retarget import Cycle, TargetRest, retarget

LIBRARY_DIR = os.path.join("quaternius", "universal_animation_library")
LIBRARY_GLB = os.path.join("Unreal-Godot", "UAL1_Standard.glb")
LIBRARY_GLB_SHA256 = "69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997"
LIBRARY_LICENCE = "CC0 1.0 (Quaternius, Universal Animation Library, Standard)"
CLIPS = ("Sprint_Loop", "Jog_Fwd_Loop", "Walk_Loop")

_RIGS: dict[str, Rig] = {}
_CYCLES: dict[tuple, tuple[Cycle, GaitReport, str]] = {}
_FOUND: dict[str, tuple[str | None, str]] = {}


def default_assets_dir() -> str:
    """Where fetch_3d_assets.py puts the packs when no other folder is given."""
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "carlegid", "assets3d")


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def find_library(assets_dir: str) -> tuple[str | None, str]:
    """(path of the verified library GLB or None, a note saying what was found); checked once per process."""
    if assets_dir not in _FOUND:
        _FOUND[assets_dir] = _find_library(assets_dir)
    return _FOUND[assets_dir]


def _find_library(assets_dir: str) -> tuple[str | None, str]:
    roots = [d for d in (assets_dir, default_assets_dir()) if d]
    for root in roots:
        folder = os.path.join(root, LIBRARY_DIR)
        path = os.path.join(folder, LIBRARY_GLB)
        if not os.path.isfile(path):
            continue
        if os.path.islink(path) or sha256_file(path) != LIBRARY_GLB_SHA256:
            return None, f"animation library at {folder} does not match its pinned SHA-256: not used"
        try:
            with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as handle:
                licence = json.load(handle).get("licence", "")
        except (OSError, ValueError):
            licence = ""
        if "CC0" not in licence:
            return None, f"animation library at {folder} has no CC0 manifest: not used"
        return path, f"motion: {LIBRARY_LICENCE}"
    return None, "motion: animation library not installed (scripts/install/fetch_3d_assets.py): procedural gait"


def load_library(path: str) -> Rig:
    if path not in _RIGS:
        with open(path, "rb") as handle:
            _RIGS[path] = read_glb(handle.read(), set(CLIPS))
    return _RIGS[path]


def fit(target: TargetRest, source: Cycle, speed: float, cadence: float, duty: float,
        samples_per_second: float) -> tuple[Cycle, GaitReport]:
    """Contacts -> stride scale -> ground solve -> bounce damping -> time warp -> crouch limit -> foot lock ->
    analysis, for one body at one pace.

    The stride scale is solved so the time the feet spend planted (at the no-slide rates) is duty / cadence per step
    for a run, or the whole step time for a walk (duty 1)."""
    source = ground_solve(target, detect_contacts(target, source))
    cycle, factor = source, 1.0
    dt = source.duration / source.samples
    wanted = 2.0 * min(duty, 1.0) / cadence if cadence > 0 else 0.0
    for _ in range(4):                              # the planted time grows ~linearly with the stride scale
        if wanted <= 0:
            break
        planted = sum(dt / r for r in interval_rates(target, cycle, speed) if r is not None)
        if planted <= 1e-6:
            break
        low, high = STRIDE_LIMITS["walk" if duty >= 1.0 else "run"]
        factor = max(low, min(high, factor * wanted / planted))
        cycle = ground_solve(target, scale_stride(target, source, factor))
    cycle = damp_bounce(target, cycle)
    timed = ground_solve(target, warp(target, cycle, speed, cadence, samples_per_second))
    timed, raised = limit_crouch(target, timed, CROUCH_LIMIT["walk" if duty >= 1.0 else "run"])
    timed, worst = lock_feet(target, timed, speed)
    timed, lifted = clear_ground(target, timed)
    report = analyse(target, timed, speed)
    report.stride_scale = factor
    report.notes.append(f"crouch limit: pelvis up to {100.0 * raised:.1f} cm; foot lock: largest correction "
                        f"{100.0 * worst:.1f} cm, ground guard {100.0 * lifted:.1f} cm")
    return timed, report


def gait_for(target: TargetRest, body_key: str, kind: str, pace_name: str, samples_per_second: float,
             assets_dir: str = "") -> tuple[Cycle, GaitReport, str]:
    """The fitted loop for one body (body_key names it in the cache), kind ("runner"/"walker") and pace."""
    speed, cadence, duty, clip = pace(kind, pace_name)
    key = (body_key, kind, pace_name, samples_per_second, assets_dir)
    if key in _CYCLES:
        return _CYCLES[key]
    path, note = find_library(assets_dir)
    source = None
    if path:
        try:
            source = retarget(load_library(path), clip, target)
        except (KeyError, ValueError, OSError) as error:
            note = f"motion: library clip {clip} unusable ({error}): procedural gait"
    if source is None:
        source = procedural_cycle(target, "walk" if kind == "walker" else "run")
    cycle, report = fit(target, source, speed, cadence, duty, samples_per_second)
    _CYCLES[key] = (cycle, report, note)
    return _CYCLES[key]
