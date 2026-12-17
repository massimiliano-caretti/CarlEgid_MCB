"""
Inside Blender: the frames rendered in chunks, with the engine's plan read between two (engine/formats/scene3d/
pacing.py is the engine's side). Pure Python (no bpy): main.py renders, this module says which frames and reads the
plan. A chunk is one animation render (the renderer stays warm: measured 0.01-0.02 s between two chunks, EEVEE and
Cycles, Blender 5.3), so a new plan takes effect within a few seconds and costs nothing measurable.

    next_chunk(queue, step, size) -> (rendered, skipped)   the frames of the next chunk; on twos every second one is
                                                            rendered and the one after it is filled on encode
    chunk_size(pace_s, chunk_s) -> int                      the frames of about chunk_s seconds (1 to 48)
    read_control(job_dir, seen) -> dict | None              the engine's newest plan (control.json), if newer
    wait_control(job_dir, seen, wait_s) -> dict | None      the same, waited for (after the probe)
"""

from __future__ import annotations

import json
import os
import time

CONTROL = "control.json"
POLL_S = 0.05
NO_LIMIT = 10 ** 6


def next_chunk(queue: list[int], step: int = 1, size: int = NO_LIMIT) -> tuple[list[int], list[int]]:
    """
    The next chunk from the head of the queue of missing frames: a run of consecutive frames (one animation render
    with frame_step = step), at most `size` of them rendered; on twos the frames between two rendered ones are
    skipped (filled with the previous frame on encode). ([], []) for an empty queue.
    """
    if not queue:
        return [], []
    step = max(1, int(step))
    run = [queue[0]]
    for frame in queue[1:]:
        if frame != run[-1] + 1 or len(run) >= size * step:
            break
        run.append(frame)
    rendered = run[::step]
    return rendered, [frame for frame in run if frame not in rendered]


def chunk_size(pace_s: float, chunk_s: float = 8.0) -> int:
    """The frames of about chunk_s seconds at pace_s seconds a frame (1 to 48)."""
    return max(1, min(48, int(round(chunk_s / max(0.01, float(pace_s or 0.0))))))


def read_control(job_dir: str, seen: int) -> dict | None:
    """The plan the engine wrote (control.json: seq, engine, samples, scale, step, denoise, redo) if newer than seen."""
    try:
        with open(os.path.join(job_dir, CONTROL), encoding="utf-8") as handle:
            control = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(control, dict):
        return None
    try:
        return control if int(control.get("seq") or 0) > seen else None
    except (TypeError, ValueError):
        return None


def wait_control(job_dir: str, seen: int, wait_s: float) -> dict | None:
    """read_control, waited for up to wait_s seconds (None: carry on as planned)."""
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        control = read_control(job_dir, seen)
        if control is not None or time.monotonic() >= deadline:
            return control
        time.sleep(POLL_S)
