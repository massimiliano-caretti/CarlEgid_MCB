"""
How the engine calibration measures one engine on one set of weights (block E2): through the very path a chat turn
takes (services.ollama.chat_stream, the turn's engine bound in turn_route; colibrì / vLLM / Strata started by
lifecycle.py), so what is measured is what a turn would get. A measure that cannot lie (RT-4): repeated requests,
cold and warm kept apart, medians and p95, each request's outcome told (calibration_probe.py), a failed attempt never
taken for a measure.

  prepare   the engine cold: CarlEgid's own Ollama models unloaded (ONLY its own: ollama_owners.py; a model of
            another program on the GPU raises GpuTaken, the run stops and the calibration waits), CarlEgid's idle
            llama-server stopped, a colibrì / vLLM / Strata server started by lifecycle.ensure (ONLY with the start
            command the owner configured; a server another program runs is used as it is and never stopped; a Strata
            CarlEgid released loads its model again at the first request)
  cold      the first request after the load: a prompt that asks for text, COLD_TOKENS tokens. Its load is the
            server's start plus the seconds to the engine's first answer of any kind (the switch to this engine);
            an answer that is only an end-of-sequence / special token or empty (Inkling's one-token warm-up) is asked
            again with the next of WARM_UPS (the engine answered: it is not broken). engines.calibration_cold_runs
            loads (the engine made cold again between them: finish, prepare; one only for a server already loaded
            that CarlEgid did not start: nothing of it is cold)
  warm      after the first load, engines.calibration_repeats rounds of PROMPTS (NUM_PREDICT tokens each, temperature 0;
            each round's prompts begin with its own words, so no prompt cache answers for the engine): time to the
            first token, decode tokens per second (the tokens after the first over the seconds after the first),
            prompt tokens per second (the longest prompt). Each answer must come from the engine measured
            (OllamaClient.served_by): a llama.cpp request that fell back to Ollama, or an "ollama" one that
            llama-server took (a YaRN or local model), is a runtime error, never a second measure of the same program
            under another engine's name
  verdict   only "ok" requests are counted (calibration_probe); a runtime error, a timeout or an out-of-memory stops
            the attempt at once; a measure is valid with a cold load and at least half of the warm requests ok, else
            a failed attempt with its reason (calibration_store keeps the last valid measure)
  finish    what it started is stopped: the server it started or woke (released: a Strata unloads its model and keeps
            running, lifecycle.release), the llama-server it started, the Ollama model it loaded while it is still
            CarlEgid's own (shielded: a cancelled run still cleans up)

The conditions are recorded with the measure (the context, the free VRAM once the engine was readied, what else is
resident, the machine's fingerprint). EngineDriver is the real one; the tests give the calibrator a fake with the
same methods.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import platform
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.core.service_views import ModelAccess
from engine.llm.engines import LABELS, LLAMACPP, OLLAMA, SERVERS, STRATA, identity
from engine.llm.engines import calibration_probe as probes
from engine.llm.engines.calibration_probe import Probe
from engine.llm.engines.calibration_store import Result
from engine.llm.engines.ollama_owners import Held, held

logger = logging.getLogger(__name__)

NUM_PREDICT = 96
COLD_TOKENS = 32                         # the first request after a load: enough tokens to tell text from an EOS
REQUEST_TIMEOUT_S = 300.0
OPTIONS = {"temperature": 0, "seed": 7, "num_predict": NUM_PREDICT}
REPEATS, COLD_RUNS = 3, 2                # engines.calibration_repeats / calibration_cold_runs when not set
MAX_REPEATS, MAX_COLD_RUNS = 10, 5
_TEXT = ("A cache keeps recently used data close to the processor so that the next read is fast. When the cache is "
         "full, an eviction policy decides which entry leaves: least recently used, least frequently used or first "
         "in first out. A write-back cache delays writes to memory until the entry is evicted, while a write-through "
         "cache writes at once. Coherence protocols keep the caches of several cores consistent. ")
PROMPTS = (
    ("short", "Answer in two sentences: what is a prime number?"),
    ("code", "Write a Python function that returns the n-th Fibonacci number iteratively. Code only, no comments."),
    ("long", _TEXT * 6 + "\nSummarise the text above in three sentences."),
)
WARM_UPS = (                              # the cold request, then the prompts asked when it ends on an EOS at once
    "Write three short sentences about the sea.",
    "Count from one to twenty in words, separated by commas.",
    "Continue this list with ten more fruits: apple, pear, plum,",
)
SERVED_BY = {OLLAMA: "", LLAMACPP: "llamacpp"}     # OllamaClient.served_by of an answer of each engine ("" = Ollama)


class GpuTaken(Exception):
    """Another program's model is on the GPU: nothing is measured, the run stops and the calibration waits."""


@dataclass
class Prepared:
    """What prepare changed, for finish to undo."""
    engine: str
    target: str
    ok: bool = True
    reason: str = ""
    started_server: bool = False                 # colibrì / vLLM / Strata started (or a released Strata woken) now
    start_s: float = 0.0                         # its start, part of the switch
    llamacpp_running: bool = False               # CarlEgid's llama-server ran before
    ollama_loaded: bool = False                  # the target was loaded by Ollama before
    extra: dict[str, Any] = field(default_factory=dict)


class EngineDriver:
    def __init__(self, services: ModelAccess, selector: Any, clock: Callable[[], float] = time.monotonic):
        self._services, self._selector, self._clock = services, selector, clock
        self._ollama_version: str | None = None

    # ------------------------------------------------------------------ builds
    async def build(self, engine: str) -> str:
        """The engine's build: another version measures again."""
        if engine == OLLAMA:
            return await self._ollama_build()
        if engine == LLAMACPP:
            backend = getattr(self._services, "llamacpp", None)
            binary = backend.binary() if backend is not None else None
            try:
                stat = os.stat(binary) if binary else None
            except OSError:
                stat = None
            return f"{binary}:{stat.st_size}:{int(stat.st_mtime)}" if stat else ""
        config = self._selector.lifecycle.config(engine)
        text = f"{config.start_command or ''}|{config.model_path or ''}|{config.url or ''}"
        if engine == STRATA:                         # its engine programs, its Terminal's folder, its installed engines
            configs = self._selector.strata_configs()
            versions = await asyncio.to_thread(identity.strata_engine_versions) if configs else []
            text += "|" + "|".join(sorted(f"{item.exe}@{item.cwd}" for item in configs) + versions)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    async def _ollama_build(self) -> str:
        if self._ollama_version is None:
            self._ollama_version = ""
            base = str(getattr(self._services.ollama, "_base_url", "") or "")
            if base:
                try:
                    from engine.core.platform.http_client import make_client

                    async with make_client("local", timeout=5) as client:
                        self._ollama_version = str((await client.get(f"{base}/api/version")).json().get("version")
                                                   or "")
                except Exception as exc:                 # unknown: the age of a measure still renews it
                    logger.debug("Ollama version not read: %s", exc)
        return self._ollama_version

    # ------------------------------------------------------------------ one engine
    def _counts(self) -> tuple[int, int]:
        """(warm rounds, cold loads): engines.calibration_repeats / calibration_cold_runs, bounded."""
        engines = getattr(getattr(self._services, "settings", None), "engines", None)

        def bounded(name: str, default: int, top: int) -> int:
            try:
                return max(1, min(top, int(getattr(engines, name, default) or default)))
            except (TypeError, ValueError):
                return default
        return bounded("calibration_repeats", REPEATS, MAX_REPEATS), bounded("calibration_cold_runs", COLD_RUNS,
                                                                             MAX_COLD_RUNS)

    async def measure(self, engine: str, target: str) -> Result:
        """One engine's measure of `target` (never raises but for a cancellation and GpuTaken: nothing measured, the
        calibration waits): a valid Result, or a failed one with its reason."""
        repeats, cold_runs = self._counts()
        cold: list[Probe] = []
        warm: list[Probe] = []
        loads: list[float] = []
        conditions: dict[str, Any] = {}
        try:
            for run in range(cold_runs):
                prepared = Prepared(engine, target)
                try:
                    await self.prepare(prepared)
                    if not prepared.ok:
                        return _failed(engine, target, probes.ERROR, prepared.reason, cold + warm)
                    if run == 0:
                        conditions = await self._conditions(engine)
                    found, load = await self._cold(target, engine, prepared.start_s)
                    cold.extend(found)
                    if load is not None:
                        loads.append(load)
                    reason = _fatal(found) or ("" if load is not None else probes.worst(p.outcome for p in found))
                    if reason:
                        return _failed(engine, target, reason, _error(found), cold + warm)
                    if run == 0:
                        warm = await self._warm(target, engine, repeats)
                        if reason := _fatal(warm):
                            return _failed(engine, target, reason, _error(warm), cold + warm)
                    if engine in SERVERS and not prepared.started_server:
                        break                            # a server loaded before: no load of it to repeat
                finally:
                    await asyncio.shield(self.finish(prepared))
            return summarise(engine, target, cold, warm, loads, conditions)
        except (asyncio.CancelledError, GpuTaken):
            raise
        except Exception as exc:
            logger.info("Engine calibration: %s on %s not measured: %s", target, engine, exc)
            return _failed(engine, target, probes.classify_error(exc), f"{type(exc).__name__}: {str(exc)[:200]}",
                           cold + warm)

    async def _cold(self, target: str, engine: str, start_s: float) -> tuple[list[Probe], float | None]:
        """The first request after a load (retried with the next of WARM_UPS while it ends on an EOS or nothing):
        its probes and the load (the server's start plus the seconds to the engine's first answer; None when no
        request wrote text)."""
        found: list[Probe] = []
        for index, text in enumerate(WARM_UPS):
            probe = await self._request(target, text, {**OPTIONS, "num_predict": COLD_TOKENS}, engine)
            probe.prompt = f"warm-up {index + 1}"
            found.append(probe)
            if probe.outcome not in probes.SILENT:
                break
        if not any(probe.outcome in (probes.OK, probes.FEW) for probe in found):
            return found, None
        return found, start_s + found[0].first_s

    async def _warm(self, target: str, engine: str, repeats: int) -> list[Probe]:
        """`repeats` rounds of PROMPTS; stops at the first fatal outcome."""
        found: list[Probe] = []
        for round_ in range(repeats):
            for name, text in PROMPTS:
                probe = await self._request(target, f"Round {round_ + 1}. {text}", OPTIONS, engine)
                probe.prompt = name
                found.append(probe)
                if probe.outcome in probes.FATAL:
                    return found
        return found

    async def _conditions(self, engine: str) -> dict[str, Any]:
        """What the measure ran under: the context, the free VRAM once the engine was readied, the other runtimes
        resident, the machine's fingerprint. Never raises (a fact not read is left out)."""
        settings = getattr(self._services, "settings", None)
        found: dict[str, Any] = {"fingerprint": fingerprint()}
        try:
            server = getattr(getattr(self._services, "remote_models", None), "endpoints", {}).get(engine) \
                if engine in SERVERS else None
            context = getattr(server, "context_window", 0) if server is not None else 0
            found["context"] = int(context or getattr(getattr(settings, "ollama", None), "num_ctx", 0) or 0)
            planner = getattr(self._services, "memory_planner", None)
            if planner is not None:
                gpu = await planner.gpu(fresh=True)
                if getattr(gpu, "available", False):
                    found["free_vram_mb"], found["total_vram_mb"] = int(gpu.free_mb), int(gpu.total_mb)
            loaded = await self._held(True)
            backend = getattr(self._services, "llamacpp", None)
            server = getattr(backend, "_server", None)
            lifecycle = getattr(self._selector, "lifecycle", None)
            found["resident"] = sorted({*(f"ollama:{name}" for name in (*loaded.own, *loaded.foreign)),
                                        *([f"llamacpp:{getattr(server, 'model', '')}"] if server is not None else []),
                                        *(f"{other}:{(lifecycle.peek(other) or {}).get('model_id', '')}"
                                          for other in SERVERS if other != engine and lifecycle is not None
                                          and hasattr(lifecycle, "peek") and lifecycle.peek(other))})
        except Exception as exc:                         # the conditions are a record, never a reason to fail
            logger.debug("Engine calibration: the conditions not all read: %s", exc)
        return found

    async def prepare(self, prepared: Prepared) -> Prepared:
        """The engine cold and ready; `prepared` records each change as it is made (finish undoes them)."""
        from engine.llm.engines import turn_route

        engine, target = prepared.engine, prepared.target
        ollama, backend = self._services.ollama, getattr(self._services, "llamacpp", None)
        prepared.llamacpp_running = getattr(backend, "_server", None) is not None
        found = await self._held(engine in SERVERS)
        if found.foreign:
            prepared.ok, prepared.reason = False, found.reason()    # finish unloads nothing of it
            raise GpuTaken(found.reason())
        if engine in SERVERS:
            started = self._clock()
            outcome = await self._selector.lifecycle.ensure(engine, target.rpartition("@")[0])
            if not outcome.ok:
                prepared.ok, prepared.reason = False, outcome.reason
                return prepared
            prepared.started_server = outcome.started or bool(getattr(outcome, "cold", False))
            prepared.start_s = self._clock() - started if prepared.started_server else 0.0
            remote = getattr(self._services, "remote_models", None)
            if remote is None or engine not in getattr(remote, "endpoints", {}):
                prepared.ok, prepared.reason = False, f"the {engine} backend is not attached (remote_models.{engine})"
                return prepared
            await remote.probe(engine)               # its model list read now (it may have just started)
            self._services.models.sync_extra()
            return prepared
        prepared.ollama_loaded = found.owns(target)
        for name in found.own:                       # cold: the switch is measured from a GPU free of CarlEgid's models
            await ollama.unload_model(name)
        if backend is not None:
            if getattr(backend, "_server", None) is not None:
                await backend.yield_to_chat("\x00engine-calibration", 0.0)   # an idle server of any model stops
            backend.route_turns()                    # the Ollama client asks it for the bound engine from now on
        elif engine == LLAMACPP:
            prepared.ok, prepared.reason = False, "the llama.cpp backend is not part of this profile"
            return prepared
        turn_route.bind(turn_route.Binding(model=target, engine=engine))
        return prepared

    async def finish(self, prepared: Prepared) -> None:
        """Stops what the measure started (a server, a llama-server, an Ollama model); logged, never raised."""
        from engine.llm.engines import turn_route

        turn_route.clear()
        try:
            if prepared.started_server:
                await self._selector.lifecycle.release(prepared.engine)
            elif prepared.engine == LLAMACPP and not prepared.llamacpp_running:
                backend = getattr(self._services, "llamacpp", None)
                if backend is not None and getattr(backend, "_server", None) is not None:
                    await backend.yield_to_chat("\x00engine-calibration", 0.0)
            elif prepared.engine == OLLAMA and prepared.ok and not prepared.ollama_loaded:
                if (await self._held(False)).owns(prepared.target):     # another program used it since: left alone
                    await self._services.ollama.unload_model(prepared.target)
        except Exception as exc:
            logger.warning("Engine calibration: %s not cleaned up after its measure: %s", prepared.engine, exc)

    async def _held(self, quiet: bool) -> Held:
        """Ollama's models, CarlEgid's and another program's (ollama_owners.py); `quiet`: an Ollama that does not
        answer holds nothing (a colibrì / vLLM measure needs no Ollama)."""
        try:
            return await held(self._services.ollama)
        except Exception:
            if not quiet:
                raise
            return Held()

    async def _request(self, target: str, text: str, options: dict[str, Any], engine: str = "") -> Probe:
        """One streamed answer as a Probe (calibration_probe): its outcome, first answer, first token, tokens and
        their seconds. Never raises but for a cancellation: an error is its outcome (runtime_error, timeout, oom),
        and so is an answer of another engine than `engine` (OllamaClient.served_by: a fallback, a model
        llama-server always serves)."""
        started, any_, first, last, chunks, final, parts = self._clock(), None, None, None, 0, {}, []

        async def read() -> None:
            nonlocal any_, first, last, chunks, final
            async for chunk in self._services.ollama.chat_stream(target, [{"role": "user", "content": text}],
                                                                 think=False, options=dict(options)):
                now = self._clock()
                any_ = any_ if any_ is not None else now
                message = chunk.get("message") or {}
                piece = f"{message.get('content') or ''}{message.get('thinking') or ''}"
                if piece:
                    first = first if first is not None else now
                    last, chunks = now, chunks + 1
                    if sum(map(len, parts)) < 4000:
                        parts.append(piece)
                if chunk.get("done"):
                    final = chunk

        served = getattr(self._services.ollama, "served_by", None)
        served = served if isinstance(served, dict) and engine in SERVED_BY else None
        if served is not None:
            served.pop(target, None)                 # this answer's program, never an earlier call's
        try:
            await asyncio.wait_for(read(), timeout=REQUEST_TIMEOUT_S)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return Probe(probes.classify_error(exc), error=f"{type(exc).__name__}: {str(exc)[:200]}")
        if served is not None and served.get(target, SERVED_BY[engine]) != SERVED_BY[engine]:
            other = served[target] or OLLAMA
            return Probe(probes.ERROR, error=f"{LABELS.get(other, other)} answered, not {LABELS[engine]}: not "
                                             f"measured as {LABELS[engine]}")
        tokens = int(final.get("eval_count") or chunks)
        outcome = probes.classify_answer("".join(parts), chunks, int(final.get("eval_count") or 0))
        if any_ is None:
            return Probe(probes.EMPTY, error="the stream ended without an answer")
        return Probe(outcome, first_s=any_ - started, ttft_s=(first - started) if first is not None else 0.0,
                     decode_s=max(0.0, last - first) if first is not None else 0.0, eval_tokens=tokens,
                     prompt_tokens=int(final.get("prompt_eval_count") or 0))


def fingerprint() -> str:
    """This computer as the measure saw it (CPU model and cores, RAM, architecture, OS), a short hash: another
    computer with the same machine key (engine.llm.speeds.store.machine_key) is told apart in the record."""
    model = platform.processor() or ""
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as handle:
            model = next((line.split(":", 1)[1].strip() for line in handle if line.lower().startswith("model name")),
                         model)
    except OSError:
        pass
    try:
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // (1 << 30)
    except (AttributeError, OSError, ValueError):
        ram = 0
    text = f"{model}|{os.cpu_count()}|{ram}|{platform.machine()}|{platform.system()}"
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _fatal(found: list[Probe]) -> str:
    return next((outcome for outcome in probes.FATAL if any(p.outcome == outcome for p in found)), "")


def _error(found: list[Probe]) -> str:
    return next((probe.error for probe in reversed(found) if probe.error), "")


def _failed(engine: str, target: str, reason: str, error: str, found: list[Probe]) -> Result:
    words = {probes.EMPTY: "the answers were empty", probes.EOS: "the model ended its answers at once (an end of "
             "sequence or a special token only)", probes.FEW: "too few tokens to measure"}
    return Result(engine=engine, target=target, ok=False, reason=reason, error=error or words.get(reason, reason),
                  method=probes.METHOD, outcomes=_outcomes(found), samples=[probe.to_dict() for probe in found])


def _outcomes(found: list[Probe]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for probe in found:
        counts[probe.outcome] = counts.get(probe.outcome, 0) + 1
    return counts


def summarise(engine: str, target: str, cold: list[Probe], warm: list[Probe], loads: list[float],
              conditions: dict[str, Any] | None = None) -> Result:
    """The verdict of an attempt: valid with a load and at least half of the warm requests ok (their medians the
    flat numbers the selector reads: warm for the steady state, cold for the switch), else failed with its reason."""
    found = [*cold, *warm]
    warm_stats, cold_stats = probes.warm_stats(warm), probes.cold_stats(loads, cold)
    good = sum(1 for probe in warm if probe.outcome == probes.OK)
    if not loads or not warm or good * 2 < len(warm) or "decode_tps" not in warm_stats or "ttft_s" not in warm_stats:
        reason = probes.worst(p.outcome for p in found) or probes.FEW
        return _failed(engine, target, reason, _error(found), found)
    return Result(engine=engine, target=target, ok=True, ttft_s=probes.median_of(warm_stats, "ttft_s"),
                  decode_tps=probes.median_of(warm_stats, "decode_tps"),
                  prompt_tps=probes.median_of(warm_stats, "prompt_tps"),
                  load_s=max(0.0, probes.median_of(cold_stats, "load_s")), method=probes.METHOD, cold=cold_stats,
                  warm=warm_stats, outcomes=_outcomes(found), conditions=dict(conditions or {}),
                  samples=[probe.to_dict() for probe in found])


__all__ = ["COLD_TOKENS", "EngineDriver", "GpuTaken", "NUM_PREDICT", "PROMPTS", "Prepared", "WARM_UPS",
           "fingerprint", "summarise"]
