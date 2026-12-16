"""
The contract between the plan and the kits (runs inside Blender; bpy is never imported here).

A kit is a module in kits/ with:

    KIT = "beach"                         # unique name, the plan's "kit" field
    ORDER = 10                            # when it runs: environment 10-29, actors and animals 30-59, camera 70,
                                          # lights and look 80-89 (lower first; equal orders run by name)
    def build(ctx: SceneContext, params: dict) -> dict:
        ...                               # makes its objects, returns what it made (JSON-safe):
        return {"objects": [...names], "notes": [...], **anything the next kits may read}

The plan (engine/formats/scene3d/plan.py) lists the kits with their params; main.py runs them in ORDER, gives each
the same SceneContext, and stores each result in ctx.results[KIT] for the kits after it (the camera reads where the
runners are, the gulls read the shoreline).

Shared places kits agree on (ctx.paths): a kit that makes a path registers it by name; a kit that needs one and
finds none uses a straight line along +X at y=0, z=0, from x=-length/2 to +length/2.

    "shoreline"  the line where sand meets sea (environment kits); people and cyclists move along it
    "track"      the line actors move along (people kits); the camera follows it

Units are metres, +Z up, the sea towards -Y, the land towards +Y; time in frames from ctx.frame_start to ctx.frame_end.
"""

from __future__ import annotations

import importlib
import pkgutil
import random
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Callable

DEFAULT_PATH_LENGTH = 120.0


@dataclass
class SceneContext:
    """What every kit receives: the scene facts, a seeded random source, shared paths and earlier results."""

    seed: int
    fps: int
    frame_start: int
    frame_end: int
    resolution: tuple[int, int]
    quality: str                                   # "preview" | "standard" | "high" (kits pick detail from it)
    job_dir: str                                   # the only folder a kit may write into (caches, baked data)
    assets_dir: str = ""                           # read-only folder of downloaded assets (animations...), "" = none
    paths: dict[str, list[tuple[float, float, float]]] = field(default_factory=dict)
    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    progress: Callable[[str], None] = print        # one short line per step, read by the engine as progress

    def rng(self, salt: str) -> random.Random:
        """A random source of its own for each kit or element: same seed, same scene, whatever runs before it."""
        return random.Random(f"{self.seed}:{salt}")

    def path(self, name: str, length: float = DEFAULT_PATH_LENGTH) -> list[tuple[float, float, float]]:
        """The named path, or the default straight line along +X when no kit made it."""
        found = self.paths.get(name)
        if found and len(found) >= 2:
            return found
        half = length / 2.0
        return [(-half, 0.0, 0.0), (half, 0.0, 0.0)]

    @property
    def frames(self) -> int:
        return self.frame_end - self.frame_start + 1


def discover() -> dict[str, ModuleType]:
    """{KIT: module} of every module in kits/ that defines KIT and build (a module without them is skipped)."""
    from . import kits

    found: dict[str, ModuleType] = {}
    for info in pkgutil.iter_modules(kits.__path__):
        module = importlib.import_module(f"{kits.__name__}.{info.name}")
        name = getattr(module, "KIT", None)
        if isinstance(name, str) and callable(getattr(module, "build", None)):
            if name in found:
                raise ValueError(f"two kits named {name!r}: {found[name].__name__} and {module.__name__}")
            found[name] = module
    return found


def run_order(steps: list[dict[str, Any]], registry: dict[str, ModuleType]) -> list[dict[str, Any]]:
    """The plan's steps ({"kit": name, "params": {...}}) sorted by their kit's ORDER, then name; unknown kits refused."""
    unknown = sorted({step["kit"] for step in steps} - set(registry))
    if unknown:
        raise ValueError(f"unknown kits: {', '.join(unknown)}")
    return sorted(steps, key=lambda step: (int(getattr(registry[step["kit"]], "ORDER", 50)), step["kit"]))
