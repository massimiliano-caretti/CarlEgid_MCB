"""
The drafter calibration (llamacpp.draft_rule, engine/llm/speeds/drafter_gain.py): while the GPU is free, with the
engine calibration's idle rules, GPU lease and watchdog (calibration.py: one job per tick, after the engine groups),
each llama.cpp model's speculation is measured with and without it on each kind of turn.

When (wanted(), owner's decision of 2026-12-09): engines.calibration and llamacpp.draft_rule on, and either
engines.selector on or a llamacpp.local_models entry that declares a draft. The default speculation alone (n-grams on
an install where the owner switched nothing on) never starts a GPU measure.

What: with the selector on, each llamacpp.local_models entry and each Ollama model opted in for llama.cpp whose start
would speculate (backend.speculation_of: a draft file such as DFlash2, the model's MTP head, prompt-lookup n-grams);
with it off, only the local models with a declared draft, and only when this build runs it (not the n-grams that
replace a draft it does not list). Measured when this machine has no measure of THAT drafter on the installed
llama-server (another file, n_max or build is measured again), or the measure is older than
engines.calibration_max_age_days; a failed one is tried again after ERROR_RETRY_S. A failed measure never replaces
a valid one (RT-4): it is kept beside it ("last_failure": error, reason, when) and the valid verdict holds.

How (measure): CarlEgid's own Ollama models unloaded (another program's model on the GPU: GpuTaken, nothing is
measured and the calibration waits), CarlEgid's idle llama-server stopped; then the model started WITHOUT its
speculation (backend.force_draft False: the start is planned as usual, so the drafter's VRAM goes to the experts),
PROMPTS of each kind answered at temperature 0 (NUM_PREDICT tokens each), the server stopped, and the same WITH it.
A drafter never changes an answer at temperature 0 (every drafted token is checked by the model), so both runs write
the same tokens. Each answer's decode speed is llama-server's own (eval_count over eval_duration), its prompt time the
seconds before its first token. The kinds are asked in KIND_ORDER: the longest prompt first, so the server's context
holds the others and no restart falls between them. A run the watchdog stops stores nothing (taken again later). At
the end the llama-server it started is stopped (the next natural start chooses by the rule) and the rule is back.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Callable

from engine.core.service_views import ModelJobs
from engine.llm.context import request_kind
from engine.llm.engines.calibration_driver import GpuTaken
from engine.llm.speeds import drafter_gain

logger = logging.getLogger(__name__)

LABEL = "llama.cpp drafter"
NUM_PREDICT = 256
REQUEST_TIMEOUT_S = 300.0
OPTIONS = {"temperature": 0, "seed": 7, "num_predict": NUM_PREDICT}
ERROR_RETRY_S = 24 * 3600.0
PLAN_TTL_S = 1800.0                      # the models to measure are looked for again after this long
STOP_NAME = "\x00drafter-calibration"    # a model name no server serves: yield_to_chat stops any idle one

_ORDERS = "\n".join(
    f"{n:03d}. The pump in room {n % 17} was checked by the {('morning', 'evening', 'night')[n % 3]} shift: pressure "
    f"{90 + n % 23} kPa, {('no leak', 'a small leak at the inlet', 'a worn seal')[n % 3]}, next check in {1 + n % 9} "
    f"days, signed by {('the plant engineer', 'the shift lead', 'the safety officer', 'the apprentice')[n % 4]}."
    for n in range(1, 81))
_MODULE = '''import json
from dataclasses import dataclass


@dataclass
class Item:
    name: str
    price: float
    quantity: int


def load_items(path):
    with open(path, encoding="utf-8") as handle:
        rows = json.load(handle)
    return [Item(row["name"], float(row["price"]), int(row["quantity"])) for row in rows]


def total_price(items, discount=0.0):
    subtotal = sum(item.price * item.quantity for item in items)
    return round(subtotal * (1 - discount), 2)


def cheapest(items):
    return min(items, key=lambda item: item.price) if items else None


def report(items, discount=0.0):
    lines = [f"{item.name}: {item.quantity} x {item.price:.2f}" for item in items]
    lines.append(f"total: {total_price(items, discount):.2f}")
    best = cheapest(items)
    if best is not None:
        lines.append(f"cheapest: {best.name}")
    return "\\n".join(lines)
'''
PROMPTS = {
    request_kind.CHAT: (
        "Explain in plain words why the sky is blue during the day and red at sunset. About two hundred words.",
        "Write a friendly letter to a neighbour inviting them to a small garden party next Saturday afternoon."),
    request_kind.CODE: (
        "Write a Python class LRUCache with get and put methods and a fixed capacity, using OrderedDict. Code only.",
        "Write a JavaScript function that parses one CSV line with quoted fields and escaped quotes. Code only."),
    request_kind.EDIT: (
        f"{_MODULE}\nRename total_price to order_total everywhere and add type hints. Return the whole file.",
        f"{_MODULE}\nAdd a one-line docstring to every function. Return the whole file, otherwise unchanged."),
    request_kind.QUOTE: (
        f"{_ORDERS}\n\nCopy, word for word, every line above about room 5, then every line about room 11.",
        f"{_ORDERS}\n\nQuote the lines numbered 040 to 052 exactly as they are written above."),
}
KIND_ORDER = (request_kind.QUOTE, request_kind.EDIT, request_kind.CODE, request_kind.CHAT)


def wanted(settings: Any, backend: Any) -> bool:
    """Whether the drafter measures may run (see the module docstring); also the engine's system job's test
    (engine/app/main.py)."""
    engines = getattr(settings, "engines", None)
    if backend is None or not bool(getattr(engines, "calibration", True)):
        return False
    if not bool(getattr(getattr(settings, "llamacpp", None), "draft_rule", False)):
        return False
    explicit = getattr(backend, "explicit_drafts", None)
    return bool(getattr(engines, "selector", False)) or bool(callable(explicit) and explicit())


def _selector_on(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "engines", None), "selector", False))


@dataclass(frozen=True)
class Job:
    model: str
    drafter: str                         # drafter_gain.drafter_key of its speculation args
    mode: str                            # what llama-server runs with it (speculation_kind.mode_of)


class DrafterCalibration:
    def __init__(self, services: ModelJobs, clock: Callable[[], float] = time.time):
        self._services, self._clock = services, clock
        self._plan: tuple[float, str, list[Job]] | None = None
        self.store = drafter_gain.store_at(services.settings.paths.data_dir)

    # ------------------------------------------------------------------ settings and parts
    @property
    def _backend(self) -> Any:
        backend = getattr(self._services, "llamacpp", None)
        return backend if callable(getattr(backend, "force_draft", None)) else None

    @property
    def on(self) -> bool:
        """wanted(): engines.calibration and llamacpp.draft_rule on, a llama.cpp backend to measure with, and the
        selector on or a local model with a declared draft."""
        return wanted(self._services.settings, self._backend)

    def build(self) -> str:
        """The llama-server measured: another build is measured again (as calibration_driver.EngineDriver.build)."""
        binary = self._backend.binary() if self._backend is not None else None
        try:
            found = os.stat(binary) if binary else None
        except OSError:
            found = None
        return f"{binary}:{found.st_size}:{int(found.st_mtime)}" if found else ""

    # ------------------------------------------------------------------ what to measure
    def _stale(self, entry: dict | None, drafter: str, build: str, now: float) -> bool:
        failure = (entry or {}).get("last_failure") or {}
        if failure.get("drafter") == drafter and failure.get("build") == build \
                and now - float(failure.get("measured_at") or 0) <= ERROR_RETRY_S:
            return False                             # failed lately: its last valid measure holds meanwhile
        if entry is None or entry.get("drafter") != drafter or entry.get("build") != build:
            return True
        age = now - float(entry.get("measured_at") or 0)
        days = float(getattr(getattr(self._services.settings, "engines", None), "calibration_max_age_days", 30) or 30)
        return age > (ERROR_RETRY_S if entry.get("error") else days * 86400)

    async def pending(self, machine: str, fresh: bool = False) -> list[Job]:
        """The models whose drafter has no fresh measure on this machine and build (cached PLAN_TTL_S)."""
        backend, now = self._backend, self._clock()
        if backend is None:
            return []
        if not fresh and self._plan is not None and self._plan[1] == machine and now - self._plan[0] < PLAN_TTL_S:
            return self._plan[2]
        from engine.llm.backends.llamacpp.speculation_kind import mode_of

        build, jobs, explicit_only = self.build(), [], not _selector_on(self._services.settings)
        for model in backend.drafter_candidates(explicit_only=explicit_only):
            try:
                args = await backend.speculation_of(model)
            except Exception as exc:                 # one model not readable: the others still measured
                logger.debug("Drafter calibration: %s not looked at: %s", model, exc)
                continue
            if explicit_only and not mode_of(args).startswith("draft"):
                continue                             # its declared draft not run by this build: n-grams, not measured
            drafter = drafter_gain.drafter_key(args) if args else ""
            if args and self._stale(self.store.get(model, machine), drafter, build, now):
                jobs.append(Job(model, drafter, mode_of(args)))
        self._plan = (now, machine, jobs)
        return jobs

    # ------------------------------------------------------------------ a measure
    async def measure(self, job: Job, machine: str) -> str:
        """Measures `job` without and with its drafter and stores the result (an error is stored too); its outcome
        in words. GpuTaken: another program's model is on the GPU, nothing measured; a cancellation stores nothing."""
        backend, build = self._backend, self.build()
        self._plan = None                            # looked for again at the next tick
        try:
            await self._prepare()
            off = await self._mode(job, False)
            on = await self._mode(job, True)
        except (asyncio.CancelledError, GpuTaken):
            raise
        except Exception as exc:
            from engine.llm.engines.calibration_probe import classify_error

            logger.info("Drafter calibration: %s not measured: %s", job.model, exc)
            failure = {"drafter": job.drafter, "mode": job.mode, "build": build, "measured_at": self._clock(),
                       "error": f"{type(exc).__name__}: {str(exc)[:200]}", "reason": classify_error(exc)}
            known = self.store.get(job.model, machine)
            if known is not None and not known.get("error") and known.get("kinds"):
                self.store.put({**known, "last_failure": failure})      # the last valid measure stays the rule's
            else:
                self.store.put({"model": job.model, "machine": machine, **failure, "kinds": {}})
            return f"drafter of {job.model} not measured ({type(exc).__name__})"
        finally:
            backend.force_draft(job.model, None)     # the rule again, whatever happened
            await asyncio.shield(self._stop())       # the next natural start chooses by the rule
        kinds = {kind: {"on_tps": on[kind]["tps"], "off_tps": off[kind]["tps"], "on_ttft_s": on[kind]["ttft_s"],
                        "off_ttft_s": off[kind]["ttft_s"], "tokens": on[kind]["tokens"]} for kind in KIND_ORDER}
        entry = {"model": job.model, "machine": machine, "drafter": job.drafter, "mode": job.mode, "build": build,
                 "measured_at": self._clock(), "error": "", "kinds": kinds}
        net = getattr(backend, "drafter_net", None)  # RT-9 engines.drafter_per_task: the VRAM of both starts
        if net is not None and (found_vram := net.vram(on.get("\x00vram", 0), off.get("\x00vram", 0),
                                                       len(PROMPTS[KIND_ORDER[0]]))):
            entry["vram"] = found_vram
        self.store.put(entry)
        found = drafter_gain.gains(entry)
        return f"drafter {job.mode} of {job.model}: " + ", ".join(f"{kind} {found[kind]:+.0%}" for kind in found)

    async def _prepare(self) -> None:
        """The GPU cold: CarlEgid's own Ollama models unloaded (never another program's: GpuTaken), its idle
        llama-server stopped."""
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
            await self._backend.yield_to_chat(STOP_NAME, 0.0)     # an idle server of any model stops
        except Exception as exc:                     # a cleanup: logged, never raised
            logger.warning("Drafter calibration: llama-server not stopped: %s", exc)

    async def _mode(self, job: Job, on: bool) -> dict[str, dict[str, float]]:
        """The model started with (on) or without its drafter: per kind its decode tokens/s, prompt seconds, tokens."""
        backend = self._backend
        backend.force_draft(job.model, on)
        await self._stop()                           # the next request starts the server in this mode
        cells: dict[str, dict[str, float]] = {}
        for kind in KIND_ORDER:
            samples = [await self._request(job.model, kind, text) for text in PROMPTS[kind]]
            server = getattr(backend, "_server", None)
            ran = getattr(server, "speculation", None)
            if ran != (job.mode if on else "none"):
                raise RuntimeError(f"llama-server ran {ran} speculation, not {job.mode if on else 'none'} (the "
                                   f"drafter may not fit in the VRAM)")
            tokens, seconds = sum(s["tokens"] for s in samples), sum(s["seconds"] for s in samples)
            if tokens <= 0 or seconds <= 0:
                raise RuntimeError(f"no tokens timed on the {kind} prompts")
            cells[kind] = {"tps": round(tokens / seconds, 3), "tokens": tokens,
                           "ttft_s": round(sum(s["ttft_s"] for s in samples) / len(samples), 4)}
        if getattr(backend, "drafter_net", None) is not None:    # RT-9: the VRAM this start took (0 = not measured)
            cells["\x00vram"] = int(getattr(getattr(backend, "_server", None), "vram_mb", 0) or 0)
        return cells

    async def _request(self, model: str, kind: str, text: str) -> dict[str, float]:
        """One answer of `kind` (the request kind set in this task, as a turn of that kind would), llama-server's own
        timings of it."""
        request_kind.set_kind(kind)
        final: dict[str, Any] = {}

        async def read() -> None:
            nonlocal final
            async for chunk in self._backend.chat_stream(model, [{"role": "user", "content": text}], think=False,
                                                         options=dict(OPTIONS)):
                if chunk.get("done"):
                    final = chunk

        await asyncio.wait_for(read(), timeout=REQUEST_TIMEOUT_S)
        tokens, nanos = int(final.get("eval_count") or 0), int(final.get("eval_duration") or 0)
        if tokens <= 1 or nanos <= 0:
            raise RuntimeError("llama-server sent no generation timings")
        return {"tokens": tokens, "seconds": nanos / 1e9, "ttft_s": int(final.get("prompt_eval_duration") or 0) / 1e9}


__all__ = ["DrafterCalibration", "Job", "KIND_ORDER", "LABEL", "PROMPTS", "wanted"]
