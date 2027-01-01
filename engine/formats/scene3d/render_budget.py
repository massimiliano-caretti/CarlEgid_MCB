"""
The time a 3D scene render takes, and a render that fits the time the call has (pure Python, deterministic). Live
2026-12-17: a goldfish bowl at quality high (Cycles on the GPU, 64 samples, 1920x1080) ran at about 16 s a frame,
reached frame 36 of 192 and was stopped at the call's ceiling (600 s) with nothing for the person. Now no render
starts that cannot finish in the time it has; the real pace is measured on the first frames and the plan fitted to
it (pacing.py), and a render that slows down is made cheaper for its remaining frames instead of being lost.

    estimate(setup, factors) -> Estimate      build, first frame, seconds a frame, encode, total
    ladder(setup, can_eevee) -> [Setup]       the cheaper setups, in the order they are tried (each keeps the
                       previous steps): fewer samples (never below the preview's), a smaller render scaled up to the
                       asked size on encode (75 %, 50 %, never under 640 pixels wide), the faster denoiser (Cycles),
                       EEVEE instead of Cycles on the GPU (from its best, then the same steps), and last the frames on
                       twos (every second frame rendered and shown twice: the asked length kept)
    changes(asked, chosen) -> [note]          what a chosen setup changed, one note each
    fit(setup, available_s, factors, can_eevee) -> Fit
                       the first setup of the ladder whose estimate fits; fewer seconds only when even the cheapest
                       does not (the last resort, said so)
    too_slow(frame_seconds, frames_left, seconds_left) -> str
                       the early-abort decision from the real frame times ("" = keep going)
    calibrated(factors, setup, frame_seconds) -> dict
                       the machine's measured speed folded into the cost model (one factor per engine and device)

The cost model, measured on this machine (RTX 3070 Laptop 8 GB, 20 CPU threads, Blender 5.3.1; docs/SCENE3D.md):
seconds a frame at 1280x720 = fixed + per sample x samples, times the pixels rendered over 1280x720.
    EEVEE on the GPU    16 samples 0.48 s on a free GPU
    Cycles on the GPU   linear in the samples: 16 1.65 s, 32 3.1 s, 64 5.8 s, 128 11 s (the goldfish bowl)
    Cycles on the CPU   64 samples 41 s; 960x540 at 8 samples 3.0 s; glass and water about 3.3 times slower
Quality high costs more per sample (Cycles: 16 bounces, the accurate denoiser; EEVEE: full-resolution ray tracing):
the live high render at 1920x1080 and 64 samples measured 16 s a frame, the model gives 16.1 s.
A factor per engine and device (1.0 until measured) scales the model to the real speed of the last renders.
"""

from __future__ import annotations

import dataclasses
import math
import statistics
from dataclasses import dataclass, field

from engine.formats.scene3d.spec import RESOLUTIONS

# the default samples per quality: the same tables as blender_side/kits/look.py (a unit test compares them)
EEVEE_SAMPLES = {"preview": 8, "standard": 16, "high": 32}
CYCLES_GPU_SAMPLES = {"preview": 12, "standard": 16, "high": 64}
CYCLES_CPU_SAMPLES = {"preview": 8, "standard": 12, "high": 32}
# never fewer samples than the preview quality's when degrading (a preview keeps its own fewer)
SAMPLE_FLOOR = {"eevee/GPU": 8, "cycles/GPU": 12, "cycles/CPU": 8}
SCALES = (75, 50)                                         # the render scale steps (per cent of the asked size)
MIN_RENDER_WIDTH = 640                                    # never rendered narrower (then scaled up on encode)
STEP = 2                                                  # on twos: every second frame rendered, shown twice
# the faster denoiser (prefilter and quality FAST): accurate denoising cost 1.7 s of a 4.6 s frame on the CPU
DENOISE_FAST = {"cycles/GPU": 0.9, "cycles/CPU": 0.65}
REFERENCE_PIXELS = 1280 * 720
# seconds a frame at 1280x720: (fixed, per sample)
COST = {"eevee/GPU": (0.2, 0.0175), "cycles/GPU": (0.2, 0.09), "cycles/CPU": (0.3, 0.66)}
HIGH_COST = {"eevee": 1.5, "cycles": 1.2}                 # quality high: more bounces, the accurate denoiser
TRANSMISSIVE_CPU = 3.3                                    # glass and water on the CPU (the GPU numbers include them)
FIRST_FRAME_S = {"eevee/GPU": 15.0, "cycles/GPU": 3.0, "cycles/CPU": 1.0}   # shaders, kernels, the BVH
BUILD_S = 8.0                                             # Blender start, the scene, Poly Haven models
# an open landscape's planner and its trees (the forest's broadleaf import: 25-30 s measured 2026-12-17), until the
# build of its kind is learned (scene3d_budget: the speed file's "build")
LANDSCAPE_BUILD_S = 20.0
PEOPLE_BUILD_S = 13.0                                     # MakeHuman bodies (measured 12.4 s for 11 people)
ENCODE_S = 3.0                                            # ffmpeg start
ENCODE_PER_MEGAPIXEL_FRAME = 0.03                         # medium preset; slow (high) twice as long
SAFETY = 1.15                                             # an estimate must fit with this much to spare
MIN_SECONDS = 2.0                                         # a video shorter than this is not worth making
FACTOR_RANGE = (0.25, 16.0)                               # a loaded machine measured 12.8 times the model
CALIBRATION_WEIGHT = 0.5                                  # the newest render's share of a factor
PACE_FRAMES = 3                                           # frames after the first before the pace is judged


@dataclass(frozen=True)
class Setup:
    """What decides a render's time."""

    engine: str                     # eevee | cycles
    device: str                     # GPU | CPU
    quality: str                    # preview | standard | high (the look's budgets)
    resolution: str                 # preview | standard | high (spec.RESOLUTIONS)
    samples: int
    seconds: float
    fps: int
    transmissive: bool = False      # glass or water in the scene
    people: bool = False            # MakeHuman people to build
    done: int = 0                   # frames already on disk (a resumed job)
    scale: int = 100                # render scale, per cent: the frames scaled up to `size` on encode
    step: int = 1                   # 2: on twos, every second frame rendered and shown twice
    denoise: str = ""               # "fast": the faster denoiser (Cycles)
    build_s: float = 0.0            # the scene's build learned for its kind (0: the model's, build_seconds)

    @property
    def key(self) -> str:
        return f"{self.engine}/{self.device}"

    @property
    def frames(self) -> int:
        return max(1, int(round(self.seconds * self.fps)))

    @property
    def size(self) -> tuple[int, int]:
        return RESOLUTIONS[self.resolution]

    @property
    def rendered(self) -> tuple[int, int]:
        """The size Blender renders at (the render scale; even numbers)."""
        width, height = self.size
        return (int(width * self.scale / 100) // 2 * 2, int(height * self.scale / 100) // 2 * 2)

    @property
    def to_render(self) -> int:
        """The frames still to render (on twos, every second one)."""
        return -(-max(0, self.frames - self.done) // max(1, self.step))


@dataclass(frozen=True)
class Estimate:
    build_s: float
    first_s: float
    frame_s: float
    frames: int                     # frames still to render
    encode_s: float

    @property
    def render_s(self) -> float:
        return self.first_s + self.frame_s * self.frames

    @property
    def total_s(self) -> float:
        return self.build_s + self.render_s + self.encode_s


@dataclass(frozen=True)
class Fit:
    setup: Setup
    estimate: Estimate
    notes: tuple[str, ...] = field(default_factory=tuple)
    fits: bool = True


def default_samples(engine: str, device: str, quality: str) -> int:
    table = EEVEE_SAMPLES if engine == "eevee" else CYCLES_GPU_SAMPLES if device == "GPU" else CYCLES_CPU_SAMPLES
    return table.get(quality, table["standard"])


def _factor(factors: dict | None, key: str) -> float:
    value = (factors or {}).get(key, 1.0)
    try:
        return min(FACTOR_RANGE[1], max(FACTOR_RANGE[0], float(value)))
    except (TypeError, ValueError):
        return 1.0


def frame_seconds(setup: Setup, factor: float = 1.0) -> float:
    """The model's seconds a frame (not the first) of a setup, times the machine's factor."""
    fixed, per_sample = COST.get(setup.key, COST["cycles/CPU"])
    width, height = setup.size
    seconds = (fixed + per_sample * setup.samples) * (width * height) / REFERENCE_PIXELS * (setup.scale / 100) ** 2
    if setup.denoise == "fast":
        seconds *= DENOISE_FAST.get(setup.key, 1.0)
    if setup.quality == "high":
        seconds *= HIGH_COST.get(setup.engine, 1.0)
    if setup.engine == "cycles" and setup.device == "CPU" and setup.transmissive:
        seconds *= TRANSMISSIVE_CPU
    return seconds * factor


def build_seconds(landscape: bool = False, people: bool = False) -> float:
    """The model's build of a scene: Blender, the scene, the models; a landscape's planner and trees; people."""
    return BUILD_S + (LANDSCAPE_BUILD_S if landscape else 0.0) + (PEOPLE_BUILD_S if people else 0.0)


def encode_seconds(setup: Setup) -> float:
    width, height = setup.size
    slow = 2.0 if setup.quality == "high" else 1.0
    return ENCODE_S + ENCODE_PER_MEGAPIXEL_FRAME * slow * setup.frames * width * height / 1e6


def estimate(setup: Setup, factors: dict | None = None) -> Estimate:
    """How long the render of a setup takes on this machine (see the module docstring)."""
    factor = _factor(factors, setup.key)
    left = setup.to_render
    build = setup.build_s or build_seconds(people=setup.people)
    first = FIRST_FRAME_S.get(setup.key, 1.0) if left else 0.0
    return Estimate(round(build, 2), first, round(frame_seconds(setup, factor), 4), left,
                    round(encode_seconds(setup), 2))


def _fits(est: Estimate, available_s: float) -> bool:
    return est.total_s * SAFETY <= available_s


def _engine_name(setup: Setup) -> str:
    return "EEVEE" if setup.engine == "eevee" else f"Cycles on the {setup.device}"


def cheaper(setup: Setup, order: tuple[str, ...] = ("samples", "scale", "denoise")) -> list[Setup]:
    """One engine's cheaper setups, each keeping the previous steps, in `order` (see the module docstring)."""
    out: list[Setup] = []
    current = setup
    for lever in order:
        if lever == "samples":
            floor = SAMPLE_FLOOR.get(current.key, 8)
            while current.samples > floor:
                current = dataclasses.replace(current, samples=max(floor, current.samples // 2))
                out.append(current)
        elif lever == "scale":
            for scale in SCALES:
                if scale < current.scale and current.size[0] * scale / 100 >= MIN_RENDER_WIDTH:
                    current = dataclasses.replace(current, scale=scale)
                    out.append(current)
        elif lever == "denoise" and current.engine == "cycles" and current.denoise != "fast" and \
                (current.device == "GPU" or current.quality == "high"):
            current = dataclasses.replace(current, denoise="fast")
            out.append(current)
    return out


def eevee_of(setup: Setup) -> Setup:
    """The EEVEE setup standing in for a Cycles one: its usual samples (at most the standard 16), the asked size."""
    return dataclasses.replace(setup, engine="eevee", device="GPU", scale=100, denoise="", step=1,
                               samples=min(EEVEE_SAMPLES.get(setup.quality, 16), 16))


def ladder(setup: Setup, can_eevee: bool = True) -> list[Setup]:
    """The cheaper setups in the order they are tried (module docstring); the last is the cheapest."""
    rungs = cheaper(setup)
    best = setup
    if setup.key == "cycles/GPU" and can_eevee:
        best = eevee_of(setup)
        rungs += [best] + cheaper(best)
    return rungs + [dataclasses.replace(rung, step=STEP) for rung in [best] + cheaper(best) if best.step < STEP]


def changes(asked: Setup, chosen: Setup) -> list[str]:
    """What the chosen setup changed from the asked one, one note each (for the answer)."""
    notes: list[str] = []
    if chosen.engine != asked.engine:
        notes.append("rendered with EEVEE instead of Cycles to finish in time (glass and water refract less truly), "
                     f"{chosen.size[0]}x{chosen.size[1]}")
    elif chosen.samples < asked.samples:
        notes.append(f"fewer samples to finish in time: {_engine_name(chosen)} {asked.samples} -> {chosen.samples}")
    if chosen.scale < asked.scale:
        notes.append("rendered at {}x{} and scaled up to {}x{} to finish in time".format(*chosen.rendered,
                                                                                      *chosen.size))
    if chosen.denoise == "fast" and asked.denoise != "fast":
        notes.append("the faster denoiser to finish in time")
    if chosen.step > asked.step:
        kept = f", so the video keeps its {chosen.seconds:g} s" if chosen.seconds == asked.seconds else ""
        notes.append(f"rendered on twos to finish in time: {chosen.fps / chosen.step:g} pictures a second, each "
                     f"shown twice{kept}")
    return notes


def fit(setup: Setup, available_s: float, factors: dict | None = None, can_eevee: bool = True) -> Fit:
    """
    The setup that finishes in available_s (build + render + encode, with SAFETY to spare): the asked one, else the
    first of the ladder that fits; fewer seconds of the cheapest only when none does; fits False when even the
    shortest video does not.
    """
    est = estimate(setup, factors)
    if _fits(est, available_s):
        return Fit(setup, est)
    current = setup
    for current in ladder(setup, can_eevee):
        est = estimate(current, factors)
        if _fits(est, available_s):
            return Fit(current, est, tuple(changes(setup, current)))
    shorter = _shortest(current, available_s, factors)              # fewer seconds: the last resort
    if shorter is None:
        return Fit(current, est, tuple(changes(setup, current)), fits=False)
    notes = changes(setup, shorter)
    notes.append(f"the video is shorter to finish in the time one call has: {setup.seconds:g} s -> "
                 f"{shorter.seconds:g} s")
    return Fit(shorter, estimate(shorter, factors), tuple(notes))


def _shortest(setup: Setup, available_s: float, factors: dict | None) -> Setup | None:
    """The longest video (whole tenths of a second, at least MIN_SECONDS) that fits; None when none does."""
    est = estimate(dataclasses.replace(setup, done=0), factors)
    per_frame = est.frame_s / max(1, setup.step) + ENCODE_PER_MEGAPIXEL_FRAME * \
        (2.0 if setup.quality == "high" else 1.0) * setup.size[0] * setup.size[1] / 1e6
    room = available_s / SAFETY - est.build_s - est.first_s - ENCODE_S
    frames = int(room / per_frame) if per_frame > 0 and room > 0 else 0
    seconds = math.floor(10 * frames / setup.fps) / 10
    if seconds < MIN_SECONDS:
        return None
    shorter = dataclasses.replace(setup, seconds=min(setup.seconds, seconds), done=0)
    while not _fits(estimate(shorter, factors), available_s) and shorter.seconds - 0.1 >= MIN_SECONDS:
        shorter = dataclasses.replace(shorter, seconds=round(shorter.seconds - 0.1, 1))
    return shorter if _fits(estimate(shorter, factors), available_s) else None


def too_slow(seconds: list[float], frames_left: int, seconds_left: float, expected_s: float = 0.0) -> str:
    """
    Why a render should stop now ("" = keep going): the frames so far (the first, with its shaders, left out; the
    median of the last five) say the frames still to render will not finish in seconds_left. Judged from
    PACE_FRAMES frames on, so one slow frame never stops a render; a first frame alone that already took longer than
    everything left stops it too.
    """
    if frames_left <= 0:
        return ""
    timed = seconds[1:]
    if len(timed) < PACE_FRAMES:
        if seconds and seconds[0] > seconds_left:
            return f"the first frame took {seconds[0]:.0f} s, more than the {max(0.0, seconds_left):.0f} s left"
        return ""
    pace = statistics.median(timed[-5:])
    if pace * frames_left <= seconds_left:
        return ""
    said = f" (estimated {expected_s:.1f} s)" if expected_s else ""
    return (f"rendering at {pace:.1f} s a frame{said}: the {frames_left} frames left need about "
            f"{pace * frames_left:.0f} s and {max(0.0, seconds_left):.0f} s are left")


def calibrated(factors: dict | None, setup: Setup, seconds: list[float]) -> dict:
    """The factors with this render's measured speed folded in (needs PACE_FRAMES frames after the first)."""
    timed = seconds[1:]
    out = dict(factors or {})
    if len(timed) < PACE_FRAMES:
        return out
    model = frame_seconds(setup, 1.0)
    if model <= 0:
        return out
    measured = statistics.median(timed) / model
    old = (factors or {}).get(setup.key)
    new = measured if old is None else (1 - CALIBRATION_WEIGHT) * _factor(factors, setup.key) + \
        CALIBRATION_WEIGHT * measured
    out[setup.key] = round(min(FACTOR_RANGE[1], max(FACTOR_RANGE[0], new)), 3)
    return out
