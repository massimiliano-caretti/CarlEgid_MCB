"""
RT-9 (engines.param_autocalibration, off by default): the bounded search of llama-server's options measured on one
model. It runs ONLY when invoked: by RT-10's GPU campaign or through the engine calibration's lease and watchdog
(run_leased: the GPU free, stopped as soon as a turn or another program wants it), never at a chat's start and never
by itself.

  prepare   the GPU cold as the drafter calibration does: CarlEgid's own Ollama models unloaded (another program's
            model on the GPU: GpuTaken, nothing measured), CarlEgid's idle llama-server stopped
  baseline  the model started with its last good set (today's options when none), then the requests below
  trials    param_space.next_trial one at a time: the model started again with the trial forced (param_tuner.force),
            the same requests, param_space.judge against the last good set (kept only when measurably faster with
            no fewer quality checks passed and nothing failed); every verdict stored at once with the identity
            (build, weights, GPU), so a stopped run keeps what it measured and goes on from there next time
  finish    the forced set dropped, the server it started stopped (the next natural start uses the last good set)

The requests (temperature 0, think off): a long prompt that is mostly read (its prompt tokens per second), a code
and a chat answer (generation tokens per second: llama-server's own timings), and QUALITY: short questions whose one
right answer is known, the count passed is the quality signal (an option that changes the answers, a KV type too
coarse for the model, shows there). A start that fails, a request that fails or runs out of memory, or a server that
did not run the options asked: the trial is unstable and rejected. A baseline that fails rolls the state back to
today's options and measures them; when today's fail too, nothing is searched.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from engine.core.service_views import ModelJobs
from engine.llm.context import request_kind
from engine.llm.engines import param_space
from engine.llm.engines.calibration_driver import GpuTaken
from engine.llm.engines.param_space import Params

logger = logging.getLogger(__name__)

LABEL = "llama.cpp options"
STOP_NAME = "\x00option-search"
NUM_PREDICT = 192
REQUEST_TIMEOUT_S = 300.0
BUDGET_S = 3600.0
OPTIONS = {"temperature": 0, "seed": 7, "num_predict": NUM_PREDICT}
HAND = {"batch": {"-b", "--batch-size"}, "flash_attn": {"-fa", "--flash-attn"},
        "cache_type": {"-ctk", "--cache-type-k", "-ctv", "--cache-type-v"}, "split_mode": {"-sm", "--split-mode"},
        "split": {"-ncmoe", "--n-cpu-moe", "-cmoe", "--cpu-moe", "-ot", "--override-tensor"}}
QUALITY = (("What is 17 multiplied by 23? Answer with the number only.", "391"),
           ("Write the word 'calibration' backwards, letters only, nothing else.", "noitarbilac"),
           ("Repeat exactly, nothing else: ZX-81 kappa 4471 delta", "ZX-81 kappa 4471 delta"),
           ("Which planet of the solar system is closest to the Sun? One word.", "Mercury"))


class ParamCalibration:
    def __init__(self, services: ModelJobs, clock: Callable[[], float] = time.monotonic):
        self._services, self._clock = services, clock

    @property
    def _backend(self) -> Any:
        return getattr(self._services, "llamacpp", None)

    async def run(self, model: str, budget_s: float = BUDGET_S) -> dict[str, Any]:
        """Searches `model`'s options within `budget_s`; a summary (GpuTaken and a cancellation are raised)."""
        backend = self._backend
        tuner = getattr(backend, "param_tuner", None)
        if tuner is None:
            return {"model": model, "ok": False, "why": "engines.param_autocalibration is off"}
        began = self._clock()
        try:
            await self._prepare()
            key, found, state = await self._state(model)
            if key is None:
                return {"model": model, "ok": False, "why": "the build, the weights or the GPU is not known"}
            baseline = await self.measure(model, param_space.good(state))
            if not baseline["ok"] and param_space.good(state) != Params():
                param_space.rollback(state, f"the last good set failed: {baseline.get('error', '')}")
                tuner.put(key, state, found)
                baseline = await self.measure(model, Params())
            if not baseline["ok"]:
                return {"model": model, "ok": False, "why": f"today's options failed: {baseline.get('error', '')}"}
            state["good_metrics"] = dict(baseline)
            verdicts = []
            while self._clock() - began < budget_s:
                trial = param_space.next_trial(state)
                tuner.put(key, state, found)
                if trial is None:
                    break
                metrics = await self.measure(model, trial)
                verdict = param_space.judge(state, trial, metrics, baseline)
                if verdict == "adopted":
                    baseline = metrics
                verdicts.append({"params": trial.label, "verdict": verdict, "metrics": metrics})
                tuner.put(key, state, found)
            return {"model": model, "ok": True, "good": param_space.good(state).label, "trials": verdicts,
                    "settled": bool(state.get("settled")), "seconds": round(self._clock() - began, 1)}
        finally:
            tuner.force(model, None)
            await asyncio.shield(self._stop())

    async def _state(self, model: str) -> tuple[str | None, dict, dict]:
        from engine.llm.backends.llamacpp.calibration import probe
        from engine.llm.engines.param_tuner import identity_of, key_of

        backend = self._backend
        binary = backend.binary()
        features = await backend.features(binary)
        profile = await backend.profile(model)
        gpu = await backend._gpu()
        found = identity_of(binary, profile.gguf_path, int(getattr(gpu, "total_mb", 0) or 0))
        key = key_of(model, found)
        state = backend.param_tuner.state(key) if key else None
        if state is None:
            fixed = tuple(backend._fixed_options(features)) if hasattr(backend, "_fixed_options") else ()
            hand = {str(arg).split("=", 1)[0] for arg in (getattr(backend._settings, "extra_args", None) or [])}
            fixed += tuple(option for option, names in HAND.items() if hand & names)   # the owner's, by hand
            state = param_space.new_state(param_space.space(
                *probe.core_counts(), features, gpus=backend._nvidia_count(), moe_in_ram=bool(profile.is_moe),
                cache_today=backend._cache_type(model), flash_today=bool(getattr(backend._settings, "flash_attn", True)),
                fixed=fixed))
        return key, found, state

    async def _prepare(self) -> None:
        from engine.llm.engines.ollama_owners import Held, held

        ollama = getattr(self._services, "ollama", None)
        try:
            found = await held(ollama)
        except Exception:                            # an Ollama that does not answer holds nothing on the GPU
            found = Held()
        if found.foreign:
            raise GpuTaken(found.reason())
        for name in found.own:
            await ollama.unload_model(name)
        await self._stop()

    async def _stop(self) -> None:
        try:
            await self._backend.yield_to_chat(STOP_NAME, 0.0)
        except Exception as exc:                     # a cleanup: logged, never raised
            logger.warning("Option search: llama-server not stopped: %s", exc)

    # ------------------------------------------------------------------ one measure
    async def measure(self, model: str, params: Params) -> dict[str, Any]:
        """The model started with `params`: {ok, decode_tps, prefill_tps, quality, error}. Never raises but for a
        cancellation (a failure is ok False with its error)."""
        from engine.llm.engines.calibration_drafters import PROMPTS

        backend = self._backend
        backend.param_tuner.force(model, params)
        await self._stop()
        try:
            read = await self._request(model, request_kind.QUOTE, PROMPTS[request_kind.QUOTE][0])
            if backend.param_tuner.applied(model) != params.label:
                raise RuntimeError(f"llama-server ran {backend.param_tuner.applied(model)}, not {params.label}")
            written = [await self._request(model, kind, PROMPTS[kind][0])
                       for kind in (request_kind.CODE, request_kind.CHAT)]
            passed = 0
            for question, answer in QUALITY:
                text = (await self._request(model, request_kind.CHAT, question))["text"]
                passed += answer.lower() in text.lower()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        tokens, seconds = sum(item["tokens"] for item in written), sum(item["seconds"] for item in written)
        if tokens <= 0 or seconds <= 0 or read["prompt_tokens"] <= 0 or read["prompt_seconds"] <= 0:
            return {"ok": False, "error": "llama-server sent no timings"}
        return {"ok": True, "decode_tps": round(tokens / seconds, 3),
                "prefill_tps": round(read["prompt_tokens"] / read["prompt_seconds"], 3), "quality": passed}

    async def _request(self, model: str, kind: str, text: str) -> dict[str, Any]:
        request_kind.set_kind(kind)
        final: dict[str, Any] = {}
        parts: list[str] = []

        async def read() -> None:
            nonlocal final
            async for chunk in self._backend.chat_stream(model, [{"role": "user", "content": text}], think=False,
                                                         options=dict(OPTIONS)):
                parts.append(str((chunk.get("message") or {}).get("content") or ""))
                if chunk.get("done"):
                    final = chunk

        await asyncio.wait_for(read(), timeout=REQUEST_TIMEOUT_S)
        return {"text": "".join(parts), "tokens": int(final.get("eval_count") or 0),
                "seconds": int(final.get("eval_duration") or 0) / 1e9,
                "prompt_tokens": int(final.get("prompt_new_tokens") or final.get("prompt_eval_count") or 0),
                "prompt_seconds": int(final.get("prompt_eval_duration") or 0) / 1e9}


async def run_leased(calibrator: Any, model: str, budget_s: float = BUDGET_S) -> str:
    """The search of `model` under the engine calibration's preemptible GPU lease and watchdog (calibration.py's
    _leased): stopped as soon as a turn, a generation, quiet mode or another program wants the GPU."""
    done: list[dict] = []
    search = ParamCalibration(calibrator._services)

    async def work() -> None:
        try:
            done.append(await search.run(model, budget_s))
        except GpuTaken as exc:
            calibrator.state["stopped_because"] = str(exc)

    await calibrator._leased(model, LABEL, work(), {model})
    stopped = calibrator.state["stopped_because"]
    outcome = f"stopped ({stopped}): the options of {model}" if stopped else \
        (f"the options of {model}: {done[0].get('good') or done[0].get('why')}" if done else
         f"the options of {model}: not measured")
    calibrator.state["last_outcome"] = outcome
    logger.info("Engine calibration %s", outcome)
    return outcome


__all__ = ["LABEL", "ParamCalibration", "QUALITY", "run_leased"]
