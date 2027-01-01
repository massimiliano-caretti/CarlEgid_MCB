"""
Calibration side of the memory planner: what the loads of a model really cost (engine/llm/context/context_calibration.py).

Every load is measured on /api/ps (size, size_vram) and compared with the free VRAM recorded when it was decided:
the calibration store learns the real cost of the context per model + quantization + cache type, and _cost_model
gives the next plans the calibrated cost (else the analytic estimate from the architecture). A load left partly on
the CPU although a smaller context fits whole is decided again ONCE at the next safe point (begin_turn, or
after_load right after the warm-up), never within a turn (the prompt-cache contract); a manual choice is kept, with
a warning in the model menu.

CalibrationMixin is part of MemoryPlanner (engine/llm/residency/memory_planner/) and uses the state its __init__ sets up.
The Ollama facts (KV cache type, parallel requests, minimum context) are looked up through the memory_planner
module at call time, where the tests replace them.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from engine.core.i18n import localization_fields, msg
from engine.llm.context.context_calibration import (
    FULL_SHARE, CostModel, calibration_key, fit_line, learned_overhead, plausible_extra, safety_mb,
)
from engine.llm.context.context_plan import (COMPUTE_BYTES_PER_TOKEN, CONTEXT_STEP, MB, compute_buffer_mb,
                                             round_context_down)
from engine.llm.residency.shared_card import shared_cost
from engine.llm.context.kv_cache import KvLayout, _as_int, _info_value, architecture_of, kv_layout

if TYPE_CHECKING:
    from engine.llm.residency.gpu_memory import GpuMemory
    from engine.llm.catalogue.model_registry import ModelInfo

logger = logging.getLogger(__name__)

# Automatic re-decisions after a measured partial load, per model and session (each one is smaller: it ends anyway)
MAX_RECALIBRATIONS = 3
# ollama.context_whole_on_gpu: a load partly on the CPU is decided again when the new context keeps the model whole,
# or is at most this share of the current one (a reload for a few thousand tokens less would cost more than it gives)
WORTH_A_RELOAD = 0.8
# The free VRAM recorded at a decision is used for the measurement of the load only if the load follows soon
LOAD_BUDGET_MAX_AGE_S = 900


def _planner():
    """The memory_planner module (imported late: it imports this one), where the Ollama facts are looked up."""
    from engine.llm.residency import memory_planner
    return memory_planner


class CalibrationMixin:
    """Measurements of the loads and the calibrated cost of the context (see the module docstring)."""

    def _calibration_entry(self, model: ModelInfo, cache_type: str) -> tuple[str, dict | None]:
        key = calibration_key(model.name, model.quantization, cache_type)
        return key, self.calibration.entry(key, int((model.size_bytes or 0) / MB), _planner().ollama_num_parallel())

    def _cost_model(self, model: ModelInfo, kv: KvLayout, cache_type: str, gpu: GpuMemory) -> CostModel:
        """size(ctx) and the VRAM needed beyond it: measured on this machine when possible, else from the architecture."""
        parallel = _planner().ollama_num_parallel()
        floor = _planner().minimum_context()
        analytic_bpt = kv.per_token * parallel + COMPUTE_BYTES_PER_TOKEN
        analytic_min = (model.size_bytes or 0) / MB + kv.bytes_for(floor, parallel) / MB + compute_buffer_mb(floor)
        _, entry = self._calibration_entry(model, cache_type)
        if self._shares_card() and gpu.available:
            shared = shared_cost(entry, analytic_bpt=analytic_bpt, analytic_min_mb=analytic_min, min_ctx=floor,
                                 reserve_mb=self._vram_reserve_mb(gpu))
            if shared is not None:
                return shared
        overhead = learned_overhead(entry, self._vram_reserve_mb(gpu)) if gpu.available else None
        points = (entry or {}).get("points") or []
        line = fit_line(points, analytic_bytes_per_token=analytic_bpt, analytic_size_min_mb=analytic_min,
                        min_ctx=floor)
        if line is None:
            return CostModel("estimated", analytic_min - analytic_bpt * floor / MB, analytic_bpt, overhead, 0)
        return CostModel("calibrated", line[0], line[1], overhead, len(points))

    @staticmethod
    def _uncertain_architecture(info: dict, kv: KvLayout) -> bool:
        """Hybrid / recurrent or unreadable architectures: the analytic estimate is the least reliable there."""
        if not kv.known:
            return True
        arch = architecture_of(info)
        return _as_int(_info_value(info, arch, "full_attention_interval")) > 1 or any(
            ".ssm." in key or key.endswith(".wkv.head_size") or "shortconv" in key for key in info)

    def _budget_now(self, name: str, running: list[dict]) -> float | None:
        """
        Free VRAM there was before the current load of `name` (recorded when it was decided, not loaded), corrected
        for the other models loaded or unloaded since. None when unknown (e.g. a load decided elsewhere).
        """
        budget = self._load_budget.get(name)
        if not budget or time.time() - budget["t"] > LOAD_BUDGET_MAX_AGE_S:
            return None
        now = {str(entry.get("name") or entry.get("model")): int((entry.get("size_vram") or 0) / MB)
               for entry in running if name not in (entry.get("name"), entry.get("model"))}
        before = budget["others"]
        return budget["free_mb"] + sum(v for k, v in before.items() if k not in now) \
            - sum(v for k, v in now.items() if k not in before)

    async def _with_served(self, name: str, gpu: GpuMemory) -> tuple[GpuMemory, float]:
        """
        (the GPU's memory now, the part of it CarlEgid's own llama-server holds for `name`: 0 = it does not serve it).
        The server is not in Ollama's /api/ps, and without it a model's own memory looked taken by somebody else: from
        the second message on, the plan of a model already whole on the GPU gave 8192 tokens instead of 36864 and its
        long chats were summarised early. A figure read before the server started (or stopped) would count its memory
        twice (or not at all): it is asked again.
        """
        holder = getattr(getattr(self, "yarn_backend", None), "gpu_holder", None)
        held = holder() if callable(holder) else None
        if held != self.__dict__.get("_served_seen"):
            self.__dict__["_served_seen"] = held
            gpu = await self.gpu(fresh=True)
        return gpu, float(held[1]) if held and self._own_server_holds(name) else 0.0

    async def _own_vram_mb(self, model: ModelInfo, loaded: dict | None, gpu: GpuMemory) -> float:
        """VRAM the loaded model would give back if reloaded: its tensors and, when measured, its other buffers."""
        if not loaded:
            return 0.0
        own = (loaded.get("size_vram") or 0) / MB
        _, entry = self._calibration_entry(model, _planner().ollama_kv_cache_type())
        if entry and entry.get("extra_mb") is not None:
            own += float(entry["extra_mb"])
        observed = self._observed.get(model.name)
        if observed and observed[3] is not None and observed[0] == int(loaded.get("context_length") or 0):
            own = max(own, observed[3] - gpu.free_mb)          # free before the load - free now = all it uses
        return own

    async def _fresh_running(self) -> list[dict]:
        """/api/ps without caches (right after a load)."""
        loaded_models = getattr(self._client, "loaded_models", None)
        try:
            running = await (loaded_models(max_age=0) if loaded_models is not None else self._client.list_running())
        except Exception:
            return await self._safe_running()
        self._running_cache = (time.monotonic(), running)
        return running

    async def _observe(self, model: ModelInfo, entry: dict) -> None:
        """
        Measures a load of the model (/api/ps): records it in the calibration and, when the model is partly on the
        CPU although a smaller context would keep it whole on the GPU, marks its context to be decided again with
        the calibrated cost at the next safe point (begin_turn / after_load: never in the middle of a turn).
        A manual choice is kept, with a warning in the model menu.
        """
        ctx, size, vram = (int(entry.get("context_length") or 0), int(entry.get("size") or 0),
                           int(entry.get("size_vram") or 0))
        if not ctx or not size or self._observed.get(model.name, (None,))[:3] == (ctx, size, vram):
            return
        gpu = await self.gpu(fresh=True)
        running = await self._safe_running()
        free_before = self._budget_now(model.name, running) if gpu.available else None
        decided = (self._decisions.get(model.name) or {}).get("num_ctx")
        if decided and decided != ctx:
            free_before = None                       # not the load decided here (another client loaded it)
        self._observed[model.name] = (ctx, size, vram, free_before)
        self._load_budget.pop(model.name, None)
        cache_type = _planner().ollama_kv_cache_type()
        key, _ = self._calibration_entry(model, cache_type)
        size_mb, vram_mb = size / MB, vram / MB
        whole = vram >= FULL_SHARE * size
        extra = overhead = None
        if free_before is not None:
            if whole:
                measured = free_before - gpu.free_mb - size_mb      # what the runtime uses beyond `size`
                extra = measured if plausible_extra(measured, size_mb) else None
            elif free_before > vram_mb:
                # Partly on the CPU: the runtime filled the GPU up to the margin it keeps for itself
                overhead = free_before - vram_mb + safety_mb(gpu.total_mb)
        self.calibration.record(key, ctx=ctx, size_mb=size_mb, vram_mb=vram_mb, file_mb=int((model.size_bytes or 0) / MB),
                                parallel=_planner().ollama_num_parallel(), extra_mb=extra, overhead_mb=overhead,
                                keep_whole=self._shares_card())
        logger.info("Load of %s measured: context %d, %d MB (%d%% on the GPU)%s", model.name, ctx, size_mb,
                    round(100 * vram / size), f", {extra:.0f} MB used beside it" if extra is not None else
                    (f", the runtime keeps {overhead:.0f} MB free" if overhead is not None else ""))
        whole_on_gpu = bool(getattr(self.policy, "whole_on_gpu", False))
        if whole_on_gpu and gpu.available and not whole and self._shares_card():
            await self._note_split(model, ctx, vram_mb, size_mb, entry)
        elif whole_on_gpu and gpu.available:
            await self._learn_whole_ceiling(model, ctx, size_mb, vram_mb, whole, cache_type)
        if whole or not gpu.available or not self.policy.adaptive or self._active_yarn(model.name):
            return
        plan, _ = await self._adaptive_plan(model, self._min_ctx.get(model.name, 0), entry)
        whole_possible = whole_on_gpu and plan.whole_ctx > 0
        if plan.num_ctx >= ctx or (plan.gpu_layers != plan.total_layers and not whole_possible):
            return                                   # no smaller context keeps it whole on the GPU: nothing to gain
        if whole_possible and plan.num_ctx > plan.whole_ctx and plan.num_ctx > ctx * WORTH_A_RELOAD:
            return                                   # still partly on the CPU and barely smaller: not worth a reload
        percent = round(100 * vram / size)
        override = self.context_override(model.name)
        if override is not None:
            note = msg("With this context only {percent}% of the model fits in GPU memory: the rest runs on the CPU "
                       "(slower). The automatic choice would be {auto}k tokens.", percent=percent,
                       auto=plan.num_ctx // 1024)
            current = self._plans.get(model.name) or {}
            self._plans[model.name] = {**current, "note": str(note), **localization_fields(note, "note_")}
            logger.warning("%s: manual context %d keeps only %d%% on the GPU (automatic: %d)", model.name, ctx,
                           percent, plan.num_ctx)
            return
        if self._recalibrations.get(model.name, 0) >= MAX_RECALIBRATIONS:
            return
        self._pending[model.name] = (f"only {percent}% on the GPU with {ctx} tokens; the calibrated cost "
                                     f"({self._costs[model.name].bytes_per_token / 1024:.1f} KB/token) allows {plan.num_ctx}")
        logger.info("Context of %s will be decided again at the next turn: %s", model.name, self._pending[model.name])

    async def _learn_whole_ceiling(self, model: ModelInfo, ctx: int, size_mb: float, vram_mb: float, whole: bool,
                                   cache_type: str) -> None:
        """
        The largest context a measured load allows with the whole model on the GPU (ollama.context_whole_on_gpu):
        a load partly on the CPU at `ctx` leaves (size - size_vram) MB off the GPU, which a context smaller by that
        much KV cache and work buffers gives back. The size of a partial load is overstated by its CPU-side buffers,
        so the ceiling errs on the safe side; a later whole load above it raises it. Measured 2026-12-12: qwen3.5:9b at
        49152 tokens, 6923 MB, 85% on the GPU on an 8 GB card.
        A whole load is remembered (the largest one): the ceiling never goes below a context MEASURED whole, and
        between that load and a partial one the GPU took at least the partial load's size_vram, which the measured
        whole load's size extends. Measured 2026-12-14 (coding rematch): whole at 20480 (5616 MB), then 88% at 36864;
        the partial load alone gave 4096, so the hold kept the split load for the rest of the run.
        """
        known = self._whole_ceiling.get(model.name, 0)
        seen = self._whole_seen.get(model.name)
        if whole:
            if not seen or ctx > seen[0]:
                self._whole_seen[model.name] = (ctx, size_mb)
            if known and ctx > known:
                self._whole_ceiling[model.name] = ctx
            return
        details = await self._model_details(model.name)
        kv = kv_layout(details.get("model_info") or {}, cache_type, details.get("attention_widths"))
        per_token = kv.per_token * _planner().ollama_num_parallel() + COMPUTE_BYTES_PER_TOKEN
        if per_token <= 0:
            return
        ceiling = max(CONTEXT_STEP, round_context_down(ctx - (size_mb - vram_mb) * MB / per_token))
        ceiling = min(ceiling, known) if known else ceiling
        if seen and seen[0] < ctx:
            room = max(0.0, (vram_mb - seen[1]) * MB / per_token)
            between = min(round_context_down(seen[0] + room), round_context_down(ctx - 1))
            ceiling = max(ceiling, seen[0], between)
        self._whole_ceiling[model.name] = ceiling
        logger.info("Context of %s: %d tokens or less keep the whole model on the GPU (measured at %d: %d%% on the "
                    "GPU)", model.name, ceiling, ctx, round(100 * vram_mb / size_mb) if size_mb else 0)

    async def measure(self, model: ModelInfo) -> None:
        """Measures the current load of the model (fresh /api/ps), if it is loaded. A re-decision stays pending."""
        entry = next((e for e in await self._fresh_running() if model.name in (e.get("name"), e.get("model"))), None)
        if entry is not None:
            await self._observe(model, entry)

    async def begin_turn(self, model: ModelInfo) -> bool:
        """
        Start of a turn (a safe point: no prompt prefix to keep yet): measures the current load of the model and
        applies a pending re-decision (the next options_for decides again; Ollama reloads the model once).
        True when the context will be decided again.
        """
        await self.measure(model)
        reason = self._pending.pop(model.name, None)
        if reason is None:
            return await self._take_room_back(model)
        self._recalibrations[model.name] = self._recalibrations.get(model.name, 0) + 1
        self._redecide.add(model.name)
        self._recalibrating[model.name] = True
        logger.info("Context of %s decided again at the start of the turn (%s)", model.name, reason)
        return True

    def replan_after_slow_mode(self, name: str, reason: str) -> bool:
        """
        Slow mode (engine/llm/residency/slow_mode.py): the model writes far below its own usual speed. Its context is decided
        again ONCE per session at the next safe point (begin_turn), from the free VRAM of that moment and never larger
        (a re-decision after a measurement). A manual choice or a llama-server model is left alone. True if planned.
        """
        if name in self._slow_replans or name in self._pending or self.context_override(name) is not None \
                or self._active_yarn(name):
            return False
        self._slow_replans.add(name)
        self._pending[name] = f"slow mode: {reason}"
        logger.info("Context of %s will be decided again at the next turn: slow mode (%s)", name, reason)
        return True

    async def after_load(self, model: ModelInfo, requested_ctx: int, min_ctx: int = 0) -> dict | None:
        """
        Right after CarlEgid loaded the model outside a turn (warm-up): measures the load; when the context must be
        decided again, the new options (the caller reloads the model now). None = the load is fine as it is.
        """
        if not await self.begin_turn(model):
            return None
        return await self.options_for(model, requested_ctx, min_ctx=min_ctx)
