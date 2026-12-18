"""
One model load measured from its parts (RT-5, engines.load_profile, on by default: it only reads): every server
CarlEgid starts itself (its llama-server, colibrì, vLLM, Strata) gets a LoadWatch from just before its start to the end
of its first request, so a 3 s load and a 252 s load can be told apart.

  before()          the weights' page-cache residency (load_probe.residency: sampled, cachestat's evicted pages too)
                    and the machine's memory (MemAvailable, SwapFree, the memory stall totals)
  started(pid)      the process's disk reads and major faults from here (/proc/<pid>/io, /proc/<pid>/stat; a server of
                    several processes, vLLM, its whole process group)
  sample()          at each readiness poll: the disk read rate since the last sample (its peak), the lowest free memory
  healthy()         the first answer of its health check (a lifecycle server's readiness checks come after)
  finish(ok)        the profile: load_s (start to ready), the bytes read from the disk and their rate, the faults, the
                    memory stalls during the load, the residency after it, the phases of the engine's own log
                    (llama-server's timestamped lines: process start, metadata, weights read + GPU upload, context,
                    server init, listening; vLLM's "Loading weights took", "Model loading took", "init engine ...
                    took", "Graph capturing finished in"), its causes (load_causes.py)
  first_request(r)  the first answered request after the load (its live-metrics record): prompt tokens, fresh tokens,
                    prompt time and speed, time to the first token, and the disk read and faults DURING it (weights
                    mapped but not read at the load are faulted in by the first prompt); the causes again

Where it goes (no store of its own): the live metrics (engine/llm/speeds/inference_metrics.py: the newest loads, and
the first request's record names its load), and the speeds store of the model and machine (engine/llm/speeds/store.py
record_load: the last LOADS_KEPT profiles, kept across restarts; an older CarlEgid ignores the key). GET /api/engines
"loads" summarises them per model (load_causes.summary).

Cost, measured 2026-12-18 on this machine (a 17.8 GB GGUF and its 0.5 GB draft on NTFS3): before() 1.0-1.4 ms, a
sample 70-150 us (once per readiness poll, 1 s), finish() with this start's log and the residency after 1.5 ms (12 ms
over a 1 MB log); before() and finish() off the event loop. Nothing is imported until a server starts.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

from engine.llm.engines import load_causes, load_probe

logger = logging.getLogger(__name__)

LOADS_KEPT = 20                          # per model and machine in the speeds store
LOG_LIMIT = 2 << 20                      # bytes of a start's own log read for its phases
FIRST_WITHIN_S = 3600.0                  # a first request later than this is not the load's
LABELS = {"llamacpp": "llama-server"}    # the live metrics' engine names (call_metering.ENGINE_NAMES)
# llama-server's timestamped lines (verbosity >= 3): "0.18.457.374 I cmn  init: ..." = minutes.seconds.ms.us since start
STAMP = re.compile(r"^(\d+)\.(\d{2})\.(\d{3})\.(\d{3}) [A-Z] ", re.MULTILINE)
MILESTONES = (("open", re.compile(r"load_model: loading model")),
              ("metadata", re.compile(r"\b(?:llama_model_loader|print_info|load):")),
              ("tensors", re.compile(r"\bload_tensors:")),
              ("context", re.compile(r"\b(?:llama_context|llama_init_from_model):")),
              ("init", re.compile(r"init: llama threadpool init|common_init_from_params:")),
              ("loaded", re.compile(r"model loaded")),
              ("listening", re.compile(r"listening on|server is listening")))
# phase name: (from milestone, to milestones: the first one present)
PHASES = {"process_s": (None, ("open",)), "metadata_s": ("open", ("metadata",)),
          "weights_s": ("metadata", ("context", "init")), "context_s": ("context", ("init",)),
          "server_s": ("init", ("loaded",)), "listen_s": ("loaded", ("listening",))}
DURATIONS = (("weights_s", re.compile(r"Loading weights took ([\d.]+) ?s")),
             ("model_load_s", re.compile(r"Model loading took [\d.]+ ?GiB(?: memory)? and ([\d.]+) ?s")),
             ("init_s", re.compile(r"init engine \(profile, create kv cache, warmup model\) took ([\d.]+) ?s")),
             ("graphs_s", re.compile(r"Graph capturing finished in ([\d.]+) ?s")))
MMAP_OVERRIDES = re.compile(r"tensor overrides to CPU are used with mmap enabled")
MMAP_FLAG = re.compile(r"mmap = (true|false)")
OFFLOADED = re.compile(r"offloaded (\d+)/(\d+) layers to GPU")


def enabled(engines: Any) -> bool:
    """engines.load_profile (on by default)."""
    return bool(getattr(engines, "load_profile", True))


def log_facts(text: str) -> dict[str, Any]:
    """The phases and flags one start printed (see PHASES / DURATIONS); a fact not printed is left out."""
    stamps: dict[str, float] = {}
    for found in STAMP.finditer(text):
        end = text.find("\n", found.end())
        line = text[found.end(): end if end >= 0 else len(text)]
        minutes, seconds, millis, micros = (int(part) for part in found.groups())
        moment = minutes * 60 + seconds + millis / 1e3 + micros / 1e6
        for name, pattern in MILESTONES:
            if name not in stamps and pattern.search(line) and (name == "open" or "open" in stamps):
                stamps[name] = moment
        if "listening" in stamps:                        # the load is over: the rest of the log is its serving
            break
    phases: dict[str, float] = {}
    for phase, (start, ends) in PHASES.items():
        end = next((stamps[name] for name in ends if name in stamps), None)
        begin = 0.0 if start is None else stamps.get(start)
        if end is not None and begin is not None and end >= begin:
            phases[phase] = round(end - begin, 3)
    for phase, pattern in DURATIONS:
        found = pattern.search(text)
        if found:
            phases[phase] = float(found.group(1))
    facts: dict[str, Any] = {"phases": phases, "timestamps": bool(stamps)}
    if MMAP_OVERRIDES.search(text):
        facts["mmap_cpu_overrides"] = True
    if flag := MMAP_FLAG.search(text):
        facts["mmap"] = flag.group(1) == "true"
    if offloaded := OFFLOADED.search(text):
        facts["gpu_layers"] = f"{offloaded.group(1)}/{offloaded.group(2)}"
    return facts


def _read_log(path: str, offset: int) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(offset)
            return handle.read(LOG_LIMIT).decode("utf-8", "replace")
    except OSError:
        return ""


def _mb(value: float | None) -> float | None:
    return None if value is None else round(value / load_causes.MB, 1)


class LoadWatch:
    """One server start, measured (see the module docstring). `probe`: load_probe or a fake with the same readers."""

    def __init__(self, engine: str, model: str, weights: list[str], *, log: str = "", log_offset: int = 0,
                 data_dir: Path | str | None = None, machine: str = "", group: bool = False, probe: Any = load_probe,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self.engine, self.model, self.weights = engine, model, [str(path) for path in weights if path]
        self.label = LABELS.get(engine, engine)
        self.log, self.log_offset, self.group = log, log_offset, group
        self.data_dir, self.machine = data_dir, machine
        self.probe, self.clock, self.wall = probe, clock, wall
        self.pid: int | None = None
        self.profile: dict[str, Any] = {"id": f"{engine}-{int(wall() * 1000)}", "at": round(wall(), 3),
                                        "engine": engine, "model": model, "ok": False, "reason": "",
                                        "weights": list(self.weights), "cost_us": {}}
        self._began = self._last_at = self._ready_at = 0.0
        self._memory0: dict[str, Any] = {}
        self._io0 = self._io_last = self._io_ready = None
        self._peak = 0.0
        self._available_min: float | None = None
        self._samples_us = 0.0
        self._first_open = False
        self.finished = False

    # ------------------------------------------------------------------ during the load
    def before(self) -> None:
        """Right before the start (off the event loop: up to a few ms)."""
        began = time.perf_counter()
        residency = self.probe.residency(self.weights)
        self._memory0 = self.probe.memory()
        self.profile.update({"weights_mb": _mb(residency.bytes) if residency.files else None,
                             "cached_before": residency.cached_share, "evicted_before": residency.evicted_share,
                             "residency_method": residency.method,
                             "mem_available_mb": _round(self._memory0.get("available_mb")),
                             "swap_free_mb": _round(self._memory0.get("swap_free_mb"))})
        self._available_min = self._memory0.get("available_mb")
        self.profile["cost_us"]["before"] = round((time.perf_counter() - began) * 1e6, 1)

    def _pids(self) -> list[int]:
        if self.pid is None:
            return []
        return self.probe.group(self.pid) if self.group else [self.pid]

    def started(self, pid: int) -> None:
        self.pid, self._began = pid, self.clock()
        self._io0 = self._io_last = self.probe.process(self._pids())
        self._last_at = self._began

    def sample(self) -> None:
        """One look during the load (cheap: two /proc files per process and /proc/meminfo)."""
        began = time.perf_counter()
        now, counters = self.clock(), self.probe.process(self._pids())
        if counters is not None and self._io_last is not None and now > self._last_at:
            rate = (counters["read_bytes"] - self._io_last["read_bytes"]) / (now - self._last_at)
            self._peak = max(self._peak, rate)
        if counters is not None:
            if self._io0 is None:
                self._io0 = counters
            self._io_last, self._last_at = counters, now
        available = self.probe.memory().get("available_mb")
        if available is not None:
            self._available_min = available if self._available_min is None else min(self._available_min, available)
        self._samples_us += (time.perf_counter() - began) * 1e6

    def healthy(self) -> None:
        if "health_s" not in self.profile and self._began:
            self.profile["health_s"] = round(self.clock() - self._began, 3)

    def finish(self, ok: bool, reason: str = "") -> dict[str, Any]:
        """The load ended (ready or not): the profile (off the event loop: the log and the residency are read)."""
        began = time.perf_counter()
        self.finished = True
        self.sample()
        self._ready_at = self.clock()
        self._io_ready = self._io_last
        memory = self.probe.memory()
        load_s = self._ready_at - self._began if self._began else None
        read = _delta(self._io0, self._io_ready, "read_bytes")
        profile = self.profile
        profile.update({"ok": bool(ok), "reason": reason[:300], "load_s": _round(load_s, 3),
                        "read_mb": _mb(read), "read_mb_s": _round(read / load_causes.MB / load_s, 1)
                        if read is not None and load_s else None,
                        "peak_mb_s": _round(self._peak / load_causes.MB, 1) if self._io0 is not None else None,
                        "rchar_mb": _mb(_delta(self._io0, self._io_ready, "rchar")),
                        "majflt": _delta(self._io0, self._io_ready, "majflt"),
                        "mem_available_min_mb": _round(self._available_min),
                        "stall_some_s": _round(_delta(self._memory0, memory, "stall_some_s"), 3),
                        "stall_full_s": _round(_delta(self._memory0, memory, "stall_full_s"), 3)})
        if ok:
            profile["cached_after"] = self.probe.residency(self.weights).cached_share
        profile["log"] = log_facts(_read_log(self.log, self.log_offset)) if self.log else {}
        profile["phases"] = profile["log"].pop("phases", {})
        profile["causes"] = load_causes.causes(profile)
        self._first_open = bool(ok)
        profile["cost_us"].update({"samples": round(self._samples_us, 1),
                                   "finish": round((time.perf_counter() - began) * 1e6, 1)})
        return profile

    # ------------------------------------------------------------------ the first request
    def awaiting_first(self, model: str = "") -> bool:
        """Still waiting for its first request, and a request of `model` can be it: the same served model (a
        llama-server's alias aside), within FIRST_WITHIN_S, its process still running."""
        if not self._first_open or self.clock() - self._ready_at > FIRST_WITHIN_S:
            return False
        if model and self.engine != "llamacpp" and model.rsplit("@", 1)[0] != self.model:
            return False
        return self.probe.process(self._pids()) is not None

    def first_request(self, record: dict[str, Any]) -> dict[str, Any]:
        """The first answered request after the load (a live-metrics record): its prompt and the disk read during it."""
        self._first_open = False
        counters = self.probe.process(self._pids())
        prompt_ms, fresh = record.get("prompt_ms"), record.get("fresh_tokens")
        tokens = fresh if fresh is not None else record.get("prompt_tokens")
        self.profile["first"] = {
            "prompt_tokens": record.get("prompt_tokens"), "fresh_tokens": fresh, "prompt_ms": prompt_ms,
            "prompt_tps": round(tokens / (prompt_ms / 1000), 1) if tokens and prompt_ms else None,
            "ttft_ms": record.get("ttft_ms"), "after_ready_s": round(self.clock() - self._ready_at, 1),
            "read_mb": _mb(_delta(self._io_ready, counters, "read_bytes")),
            "majflt": _delta(self._io_ready, counters, "majflt")}
        self.profile["causes"] = load_causes.causes(self.profile)
        self.persist()
        return self.profile

    # ------------------------------------------------------------------ where it goes
    def persist(self) -> None:
        """The profile into the speeds store of the model and machine (nothing without a data folder or machine)."""
        if not self.data_dir or not self.machine:
            return
        try:
            from engine.llm.speeds.store import store_in

            store_in(self.data_dir).record_load(self.model, self.machine, self.profile, LOADS_KEPT)
        except Exception as exc:                     # a measure never breaks a start or a request
            logger.warning("Load profile of %s not saved: %s", self.model, exc)


def _delta(first: dict | None, last: dict | None, key: str) -> Any:
    if not first or not last or first.get(key) is None or last.get(key) is None:
        return None
    return max(0, last[key] - first[key])


def _round(value: Any, digits: int = 1) -> float | None:
    return round(float(value), digits) if isinstance(value, (int, float)) else None


async def publish(watch: LoadWatch, gpu: Callable | None = None) -> dict[str, Any]:
    """The finished watch into the live metrics (and, ready, as the one awaiting its first request) and the store.
    gpu: what tells the card's total memory for the machine key when the caller has none (None: nvidia-smi)."""
    import asyncio

    from engine.llm.speeds import inference_metrics

    store = inference_metrics.metrics()
    store.add_load(watch.profile)
    if watch.profile.get("ok"):
        store.expect_first(watch.label, watch)
    if watch.data_dir and not watch.machine:
        watch.machine = await machine(gpu)
    await asyncio.to_thread(watch.persist)
    logger.info("Model load of %s on %s: %s s, %s MB read, cached before %s, causes %s", watch.model, watch.engine,
                watch.profile.get("load_s"), watch.profile.get("read_mb"), watch.profile.get("cached_before"),
                [cause["cause"] for cause in watch.profile.get("causes") or []] or "none")
    return watch.profile


async def machine(gpu: Callable | None = None) -> str:
    """The speeds store's machine key (engine/llm/speeds/machine.py): its cached value, else from the card's total."""
    from engine.llm.speeds import machine as machines
    from engine.llm.speeds.store import machine_key

    if machines._MACHINE:
        return machines._MACHINE[0]
    if gpu is not None:
        try:
            return machine_key(int(getattr(await gpu(), "total_mb", 0) or 0))
        except Exception:
            return ""
    from types import SimpleNamespace

    return await machines.current_machine(SimpleNamespace())


def recent(data_dir: Path | str | None, machine_key: str = "", live: list[dict] | None = None) -> list[dict[str, Any]]:
    """Every load profile kept: the speeds store's (this machine's when given) and the live ones not saved there
    (live: a copy of the live metrics' loads taken on the event loop; None = read them here)."""
    if live is None:
        from engine.llm.speeds import inference_metrics

        live = list(inference_metrics.metrics().loads)
    kept: dict[str, dict] = {}
    if data_dir:
        from engine.llm.speeds.store import store_in

        for profile in store_in(data_dir).loads(machine_key):
            kept[str(profile.get("id"))] = profile
    for profile in live:
        kept[str(profile.get("id"))] = profile
    return sorted(kept.values(), key=lambda profile: float(profile.get("at") or 0.0))


__all__ = ["LOADS_KEPT", "LoadWatch", "enabled", "log_facts", "machine", "publish", "recent"]
