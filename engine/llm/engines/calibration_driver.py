"""
How the engine calibration measures one engine on one set of weights (block E2): through the very path a chat turn
takes (services.ollama.chat_stream, the turn's engine bound in turn_route; colibrì / vLLM / Strata started by
lifecycle.py), so what is measured is what a turn would get.

  prepare   the engine cold: CarlEgid's own Ollama models unloaded (ONLY its own: ollama_owners.py; a model of
            another program on the GPU raises GpuTaken, the run stops and the calibration waits), CarlEgid's idle
            llama-server stopped, a colibrì / vLLM / Strata server started by lifecycle.ensure (ONLY with the start
            command the owner configured; a server another program runs is used as it is and never stopped; a Strata
            CarlEgid released loads its model again at the first request)
  load      a one-token answer from cold: the seconds a switch to this engine costs
  samples   PROMPTS, each NUM_PREDICT tokens at temperature 0: time to the first token, decode tokens per second
            (the tokens after the first over the seconds after the first), prompt tokens per second; each answer
            must come from the engine measured (OllamaClient.served_by): a llama.cpp request that fell back to Ollama,
            or an "ollama" one that llama-server took (a YaRN or local model), is a failed measure, never a second
            measure of the same program under another engine's name
  finish    what it started is stopped: the server it started or woke (released: a Strata unloads its model and keeps
            running, lifecycle.release), the llama-server it started, the Ollama model it loaded while it is still
            CarlEgid's own (shielded: a cancelled run still cleans up)

EngineDriver is the real one; the tests give the calibrator a fake with the same three methods.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import statistics
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.core.service_views import ModelAccess
from engine.llm.engines import LABELS, LLAMACPP, OLLAMA, SERVERS, STRATA, identity
from engine.llm.engines.calibration_store import Result
from engine.llm.engines.ollama_owners import Held, held

logger = logging.getLogger(__name__)

NUM_PREDICT = 96
REQUEST_TIMEOUT_S = 300.0
OPTIONS = {"temperature": 0, "seed": 7, "num_predict": NUM_PREDICT}
_TEXT = ("A cache keeps recently used data close to the processor so that the next read is fast. When the cache is "
         "full, an eviction policy decides which entry leaves: least recently used, least frequently used or first "
         "in first out. A write-back cache delays writes to memory until the entry is evicted, while a write-through "
         "cache writes at once. Coherence protocols keep the caches of several cores consistent. ")
PROMPTS = (
    ("short", "Answer in two sentences: what is a prime number?"),
    ("code", "Write a Python function that returns the n-th Fibonacci number iteratively. Code only, no comments."),
    ("long", _TEXT * 6 + "\nSummarise the text above in three sentences."),
)
WARM_UP = "Say OK."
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
    async def measure(self, engine: str, target: str) -> Result:
        """One engine's measure of `target` (never raises but for a cancellation and GpuTaken: nothing measured, the
        calibration waits)."""
        prepared = Prepared(engine, target)
        try:
            await self.prepare(prepared)
            if not prepared.ok:
                return Result(engine=engine, target=target, ok=False, error=prepared.reason)
            started = self._clock()
            await self._request(target, WARM_UP, {**OPTIONS, "num_predict": 1}, engine)
            load_s = prepared.start_s + (self._clock() - started)
            samples = [{"prompt": name, **await self._request(target, text, OPTIONS, engine)}
                       for name, text in PROMPTS]
            return summarise(engine, target, samples, load_s)
        except (asyncio.CancelledError, GpuTaken):
            raise
        except Exception as exc:
            logger.info("Engine calibration: %s on %s not measured: %s", target, engine, exc)
            return Result(engine=engine, target=target, ok=False, error=f"{type(exc).__name__}: {str(exc)[:200]}")
        finally:
            await asyncio.shield(self.finish(prepared))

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

    async def _request(self, target: str, text: str, options: dict[str, Any], engine: str = "") -> dict[str, Any]:
        """One streamed answer: its first token, its tokens and their seconds. RuntimeError when another engine than
        `engine` answered (OllamaClient.served_by: a fallback, a model llama-server always serves)."""
        started, first, last, chunks, final = self._clock(), None, None, 0, {}

        async def read() -> None:
            nonlocal first, last, chunks, final
            async for chunk in self._services.ollama.chat_stream(target, [{"role": "user", "content": text}],
                                                                 think=False, options=dict(options)):
                message = chunk.get("message") or {}
                if message.get("content") or message.get("thinking"):
                    now = self._clock()
                    first = first if first is not None else now
                    last, chunks = now, chunks + 1
                if chunk.get("done"):
                    final = chunk

        served = getattr(self._services.ollama, "served_by", None)
        served = served if isinstance(served, dict) and engine in SERVED_BY else None
        if served is not None:
            served.pop(target, None)                 # this answer's program, never an earlier call's
        await asyncio.wait_for(read(), timeout=REQUEST_TIMEOUT_S)
        if first is None:
            raise RuntimeError("no token answered")
        if served is not None and served.get(target, SERVED_BY[engine]) != SERVED_BY[engine]:
            other = served[target] or OLLAMA
            raise RuntimeError(f"{LABELS.get(other, other)} answered, not {LABELS[engine]}: not measured as "
                               f"{LABELS[engine]}")
        return {"ttft_s": first - started, "decode_s": max(0.0, last - first),
                "eval_tokens": int(final.get("eval_count") or chunks),
                "prompt_tokens": int(final.get("prompt_eval_count") or 0)}


def summarise(engine: str, target: str, samples: list[dict[str, Any]], load_s: float) -> Result:
    """The medians of the samples (the prompt speed from the longest prompt)."""
    decode = [(s["eval_tokens"] - 1) / s["decode_s"] for s in samples if s["eval_tokens"] > 1 and s["decode_s"] > 0]
    ttft = [s["ttft_s"] for s in samples if s["ttft_s"] > 0]
    longest = max(samples, key=lambda s: s.get("prompt_tokens") or 0)
    prompt_tps = longest["prompt_tokens"] / longest["ttft_s"] if longest.get("prompt_tokens") and \
        longest["ttft_s"] > 0 else 0.0
    if not decode or not ttft:
        return Result(engine=engine, target=target, ok=False, error="too few tokens to measure",
                      samples=_rounded(samples))
    return Result(engine=engine, target=target, ok=True, ttft_s=statistics.median(ttft),
                  decode_tps=statistics.median(decode), prompt_tps=prompt_tps, load_s=max(0.0, load_s),
                  samples=_rounded(samples))


def _rounded(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: round(value, 4) if isinstance(value, float) else value for key, value in sample.items()}
            for sample in samples]


__all__ = ["EngineDriver", "GpuTaken", "NUM_PREDICT", "PROMPTS", "Prepared", "summarise"]
