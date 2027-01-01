"""
The garbage collector's full collections during chat turns (TODO_LIST PERF-14), offline: the turns of
bench/latency/engine_overhead.py (the real ChatRunner, a scripted model, the suite's isolated settings, the engine's
background start-up and its heap freeze) with every full collection timed and placed inside a turn or between turns.

  RECORD   every full (oldest-generation) collection after the start-up freeze: its length, what it freed, and
           whether it fell inside a turn (start of the stream to its end) or between turns; the RSS when the turns
           start and at the end; the idle keeper's own counters (engine/core/perf/loop_lag.py IDLE_HEAP).
  PAUSE    --pause-ms: think time after each turn, as a person reading the answer (the idle keeper acts only once
           CarlEgid has been idle 1 s: without a pause it never does). --uvloop: uvloop's event loop, as uvicorn
           runs the engine (asyncio's own loop keeps a cancelled timer, and the context it holds, until its time).
  LEAK     --leak-check: at the end everything frozen is unfrozen and collected: what that frees is the cyclic garbage
           a freeze had hidden from the collector (a freeze while a turn's cycle was still alive), counted with its
           main types; and the unfrozen survivors a full collection walks at the end, by type.
  TARGETS  no full collection over 20 ms inside a turn (PERF-14).

A/B of the keeper: --setting performance.gc_idle_collect=false. Runs are long with a pause (1,000 turns x 1.1 s).

    python bench/latency/gc_pauses.py [--pause-ms 1100] [--leak-check] [--json out.json]
        [engine_overhead options: --scenarios light tools mixed --light 20 --tools 20 --mixed 24 --repeats 3 ...]
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import gc
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bench.latency import engine_overhead as overhead  # noqa: E402

TARGET_MS = 20.0                 # PERF-14: no full collection longer than this inside a turn


class Recorder:
    """The full collections (gc.callbacks) and the turn windows (time.monotonic)."""

    def __init__(self) -> None:
        self.collections: list[dict] = []        # {"at", "ms", "collected"}
        self.windows: list[tuple[float, float]] = []
        self._started = 0.0

    def on_gc(self, phase: str, info: dict) -> None:
        if info["generation"] != 2:
            return
        if phase == "start":
            self._started = time.monotonic()
            return
        self.collections.append({"at": time.monotonic(), "ms": (time.monotonic() - self._started) * 1000,
                                 "collected": info.get("collected", 0)})

    def inside(self, at: float) -> bool:
        return any(start <= at <= end for start, end in self.windows)


def wrap_turns(recorder: Recorder, pause_s: float) -> None:
    """ChatRunner.stream_turn records its window and, with a pause, waits after the turn (the bench's own wait)."""
    from engine.agents.chat.runner import ChatRunner

    original = ChatRunner.stream_turn

    async def stream_turn(self, *args, **kwargs):
        started = time.monotonic()
        try:
            async for event in original(self, *args, **kwargs):
                yield event
        finally:
            recorder.windows.append((started, time.monotonic()))
        if pause_s > 0:
            await asyncio.sleep(pause_s)

    ChatRunner.stream_turn = stream_turn


def rss_mb() -> float:
    try:
        with open("/proc/self/status", encoding="utf-8") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


def spread(values: list[float]) -> dict:
    ordered = sorted(values)
    return {"n": len(ordered), "median": round(statistics.median(ordered), 1) if ordered else 0.0,
            "max": round(ordered[-1], 1) if ordered else 0.0, "total": round(sum(ordered), 1)}


def split(recorder: Recorder, after: float) -> dict:
    """The full collections from `after` on (the measured turns' start), inside a turn and between turns."""
    later = [entry for entry in recorder.collections if entry["at"] >= after]
    inside = [entry["ms"] for entry in later if recorder.inside(entry["at"])]
    between = [entry["ms"] for entry in later if not recorder.inside(entry["at"])]
    return {"inside_turns": spread(inside), "between_turns": spread(between),
            "freed_inside": sum(entry["collected"] for entry in later if recorder.inside(entry["at"]))}


def leak_check() -> dict:
    """Unfreeze everything, then one collection keeping what it finds: the cyclic garbage the freezes had hidden."""
    gc.collect()
    frozen = gc.get_freeze_count()
    alive = gc.get_objects(generation=2)             # what a full collection walks now: the unfrozen survivors
    survivors = {"n": len(alive), "types": dict(collections.Counter(type(item).__name__ for item in alive)
                                                .most_common(8))}
    del alive
    gc.unfreeze()
    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        gc.collect()
    finally:
        gc.set_debug(0)
    found = list(gc.garbage)
    gc.garbage.clear()
    kinds = collections.Counter(type(item).__name__ for item in found).most_common(8)
    return {"frozen": frozen, "hidden_garbage": len(found), "types": dict(kinds), "survivors": survivors}


def verdict(result: dict) -> dict:
    worst = result["collections"]["inside_turns"]["max"]
    return {"full_collection_in_turn_ms": {"value": worst, "target": TARGET_MS, "met": worst <= TARGET_MS}}


def report(result: dict) -> str:
    inside, between = result["collections"]["inside_turns"], result["collections"]["between_turns"]
    lines = [f"turns {result['turns']}, pause {result['pause_ms']} ms, {result['loop']} loop, "
             f"settings {result['settings'] or 'as shipped'}",
             f"full collections inside turns:  n={inside['n']} median={inside['median']} ms max={inside['max']} ms "
             f"total={inside['total']} ms (freed {result['collections']['freed_inside']} objects)",
             f"full collections between turns: n={between['n']} median={between['median']} ms max={between['max']} ms",
             f"RSS at the first turn {result['rss_mb']['start']:.0f} MB, at the end {result['rss_mb']['end']:.0f} MB",
             f"idle keeper: {result['idle_heap']}"]
    if result.get("leak"):
        leak = result["leak"]
        lines.append(f"leak check: {leak['hidden_garbage']} objects of cyclic garbage hidden among {leak['frozen']} "
                     f"frozen {leak['types']}")
        lines.append(f"unfrozen survivors at the end (what a full collection walks): {leak['survivors']}")
    for key, target in result["targets"].items():
        lines.append(f"target {key} value {target['value']} target {target['target']} "
                     f"{'MET' if target['met'] else 'NOT MET'}")
    return "\n".join(lines)


async def measure(services, args, workspace: Path, recorder: Recorder) -> dict:
    """engine_overhead.measure, with the RSS and the start of the turns noted once the start-up is over."""
    from engine.app import warm_up

    marks: dict = {}
    original = warm_up.background_startup

    async def startup(services_):
        await original(services_)
        marks["after"], marks["rss"] = time.monotonic(), rss_mb()

    warm_up.background_startup = startup
    try:
        results = await overhead.measure(services, args, workspace)
    finally:
        warm_up.background_startup = original
    results["_after"], results["_rss"] = marks.get("after", 0.0), marks.get("rss", 0.0)
    return results


def arguments(argv: list[str] | None = None) -> tuple[argparse.Namespace, argparse.Namespace]:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pause-ms", type=float, default=0.0, help="think time after each turn")
    parser.add_argument("--leak-check", action="store_true", help="unfreeze and count the hidden cyclic garbage")
    parser.add_argument("--uvloop", action="store_true", help="the turns on uvloop's event loop, as uvicorn runs them")
    parser.add_argument("--json", default="")
    own, rest = parser.parse_known_args(argv)
    return own, overhead.arguments(rest)


def main(argv: list[str] | None = None) -> int:
    own, args = arguments(argv)
    recorder = Recorder()
    gc.callbacks.append(recorder.on_gc)
    wrap_turns(recorder, own.pause_ms / 1000.0)
    with tempfile.TemporaryDirectory(prefix="carlegid_gc_pauses_") as folder:
        services = overhead.isolated_services(Path(folder) / "engine")
        workspace = Path(folder) / "project"
        workspace.mkdir()
        (workspace / "notes.txt").write_text("hello\n", encoding="utf-8")
        factory = None
        if own.uvloop:
            import uvloop

            factory = uvloop.new_event_loop
        results = asyncio.run(measure(services, args, workspace, recorder), loop_factory=factory)
        services.database.close()
        from engine.core.perf import IDLE_HEAP

        result = {"turns": len(recorder.windows), "pause_ms": own.pause_ms, "settings": args.setting,
                  "loop": "uvloop" if own.uvloop else "asyncio",
                  "collections": split(recorder, results["_after"]),
                  "rss_mb": {"start": round(results["_rss"], 1), "end": round(rss_mb(), 1)},
                  "idle_heap": IDLE_HEAP.stats(), "overhead": results["scenarios"]}
        gc.callbacks.remove(recorder.on_gc)
        if own.leak_check:
            result["leak"] = leak_check()
    result["targets"] = verdict(result)
    print(report(result))
    if own.json:
        Path(own.json).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    sys.stdout.flush()
    os._exit(0)                # the engine's daemon threads and executors are not waited for: the numbers are out


if __name__ == "__main__":
    sys.exit(main())
