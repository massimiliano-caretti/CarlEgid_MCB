"""MemoryPlanner: the context window and GPU layers of every model call, from measurements."""

from __future__ import annotations

import json
import math
import time
from dataclasses import replace
from pathlib import Path

from engine.core.i18n import localization_fields
from engine.llm.context.context_builder import token_factor
from engine.llm.context.context_calibration import UNCALIBRATED_HYBRID_FACTOR, CalibrationStore, CostModel
from engine.llm.context.context_plan import (  # noqa: F401  (re-exported: the public import path of these names)
    BYTES_PER_PARAMETER_ESTIMATE, COMPUTE_BYTES_PER_TOKEN, CONTEXT_STEP, DEFAULT_CPU_MAX_REREAD_S, DEFAULT_MAX_REREAD_S,
    DEFAULT_QUALITY_CAPS, FIT_MARGIN_MB, GROWTH_RATIO, HEADROOM_RATIO, MB, ContextPlan, compute_buffer_mb, format_size,
    gpu_layers_for, parameter_billions, parse_quality_caps, plan_context, quality_cap, round_context,
    round_context_down)
from engine.llm.residency.backend_yield import planner_yield
from engine.llm.residency.gpu_memory import GpuMemory, query_gpu_memory, query_ram_memory
from engine.llm.context.kv_cache import (  # noqa: F401  (re-exported)
    ATTENTION_K, ATTENTION_V, FALLBACK_KV_BYTES_PER_TOKEN, FALLBACK_LAYERS, KV_BYTES_PER_ELEMENT, SWA_GLOBAL_EVERY,
    KvLayout, _as_int, _info_value, active_share, architecture_of, attention_widths_from_tensors, kv_bytes_per_token,
    kv_layout)
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.residency.planner_calibration import (  # noqa: F401  (re-exported)
    LOAD_BUDGET_MAX_AGE_S, MAX_RECALIBRATIONS, WORTH_A_RELOAD, CalibrationMixin)
from engine.llm.context.turn_context_pin import TurnPinMixin
from engine.llm.context.context_hold import ContextHoldMixin, MemoryAllowanceMixin
from engine.llm.context.yarn import (  # noqa: F401  (re-exported)
    YARN_ARCHITECTURES, YARN_MAX_FACTOR, YARN_MODES, YarnDecision, YarnMixin, decide_yarn, yarn_note, yarn_supported)

from engine.llm.residency.memory_planner.policy import (
    ALL_MODELS,
    AUTO_VRAM_RESERVE_RATIO,
    CPU_PREFILL_TOKENS_PER_S_PER_B,
    ContextPolicy,
    DETAILS_CACHE_S,
    GPU_QUERY_CACHE_S,
    LOW_VRAM_RATIO,
    MIN_PREFILL_SAMPLE_TOKENS,
    RAM_RESERVE_MB,
    RAM_RESERVE_RATIO,
    _reason,
    logger,
    minimum_context,
    normalize_context_choice,
)
from engine.llm.residency.memory_planner import policy as _policy_module   # patched names: read at call time

class MemoryPlanner(CalibrationMixin, YarnMixin, TurnPinMixin, ContextHoldMixin, MemoryAllowanceMixin):
    def __init__(self, client: OllamaClient, default_num_ctx: int, gpu_layers: int | str = "auto",
                 overrides_file: Path | None = None, policy: ContextPolicy | None = None):
        self._client = client
        self._default_num_ctx = default_num_ctx
        self._gpu_layers = gpu_layers
        self.policy = policy or ContextPolicy()
        self._decisions: dict[str, dict] = {}      # model -> options chosen while it is loaded
        self._plans: dict[str, dict] = {}          # model -> why that context (model menu, resources panel)
        self._gpu_cache: tuple[float, GpuMemory] | None = None
        self._running_cache: tuple[float, list[dict]] | None = None
        self._details: dict[str, tuple[float, dict]] = {}   # model -> (time, {model_info, attention_widths})
        self._prefill_tps: dict[str, float] = {}   # model -> measured prefill tokens/s (CPU-only speed cap)
        # Manual context choices of the model menu (model or "*" -> tokens | "max"), kept across restarts
        self._overrides_file = overrides_file
        self._overrides: dict[str, int | str] = self._load_overrides()
        self._redecide: set[str] = set()           # models whose choice changed: decide again at the next call
        self.yarn_backend = None                   # LlamaCppBackend (set by attach_llamacpp_backend), for YaRN
        self._yarn: dict[str, YarnDecision] = {}   # models served with YaRN by llama-server
        self.ram = query_ram_memory                # injectable (tests)
        # What Ollama really allocated for each load (engine/llm/context/context_calibration.py): the cost of the context
        self.calibration = CalibrationStore(overrides_file.parent / "context_calibration.json" if overrides_file else None)
        self._observed: dict[str, tuple] = {}         # model -> (context, size, size_vram) of the last load measured
        self._load_budget: dict[str, dict] = {}       # model -> free VRAM and the other models when its load was decided
        self._pending: dict[str, str] = {}            # model -> why its context is decided again at the next turn
        self._reload_to: dict[str, int] = {}          # model -> context decided while it is loaded with another one
        self._recalibrations: dict[str, int] = {}     # model -> automatic re-decisions in this session
        self._slow_replans: set[str] = set()          # models re-planned once after a slow mode (slow_mode.py)
        self._costs: dict[str, CostModel] = {}        # model -> memory cost used by its last plan
        self._recalibrating: dict[str, bool] = {}     # model -> its next decision is a measured re-decision
        self._min_ctx: dict[str, int] = {}            # model -> context the last request needed (prompt + tools)
        self._whole_ceiling: dict[str, int] = {}      # model -> largest context a measured load allows whole on the GPU
        self._whole_fit: dict[str, int] = {}          # model -> largest whole-on-GPU context of its last plan (0 = none)
        self._whole_seen: dict[str, tuple[int, float]] = {}   # model -> (context, MB) of its largest load seen whole
        self._init_turn_pin(overrides_file)           # one context per turn, learned warm-up need

    # ------------------------------------------------------------------ #
    # Manual context choice
    # ------------------------------------------------------------------ #

    def _load_overrides(self) -> dict[str, int | str]:
        if not self._overrides_file:
            return {}
        try:
            data = json.loads(self._overrides_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        overrides = {}
        for name, choice in (data if isinstance(data, dict) else {}).items():
            try:
                normalized = normalize_context_choice(choice)
            except ValueError:
                continue
            if normalized != "auto":
                overrides[str(name)] = normalized
        return overrides

    def _save_overrides(self) -> None:
        if not self._overrides_file:
            return
        try:
            from engine.core.atomic_write import atomic_write

            self._overrides_file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._overrides_file, json.dumps(self._overrides, indent=2))   # never half-written
        except OSError as exc:
            logger.warning("Context choices not saved: %s", exc)

    def context_overrides(self) -> dict[str, int | str]:
        return dict(self._overrides)

    def context_override(self, model_name: str) -> int | str | None:
        """The manual choice for a model (its own, else the one for every model), None = automatic."""
        return self._overrides.get(model_name, self._overrides.get(ALL_MODELS))

    def set_context_override(self, model_name: str, choice) -> bool:
        """
        Sets the menu choice of a model ("*" = every model). Returns True when it changed: the context is
        then decided again at the next call (the loaded model is reloaded once by Ollama with the new size).
        """
        normalized = normalize_context_choice(choice)
        previous = self._overrides.get(model_name)
        if normalized == "auto":
            self._overrides.pop(model_name, None)
        else:
            self._overrides[model_name] = normalized
        if previous == (None if normalized == "auto" else normalized):
            return False
        self._save_overrides()
        if model_name == ALL_MODELS:
            self._redecide.update(self._decisions)
        else:
            self._redecide.add(model_name)
        logger.info("Context of %s set to %s: decided again at the next call", model_name, normalized)
        return True

    @staticmethod
    def override_tokens(choice: int | str, cap: int, requested_ctx: int) -> int:
        if choice == "max":
            return cap or requested_ctx
        return min(int(choice), cap) if cap else int(choice)

    async def fit_estimate(self, model: ModelInfo, context: int, model_info: dict | None = None) -> dict:
        """
        Rough check that weights + KV cache of `context` tokens fit in the VRAM available to this model
        (free VRAM + what the model itself already holds). fits None = no GPU detected.
        """
        cache = _policy_module.ollama_kv_cache_type()
        widths = None
        if model_info is None:
            details = await self._model_details(model.name)
            model_info, widths = details.get("model_info"), details.get("attention_widths")
        kv = kv_layout(model_info, cache, widths)
        kv_mb = int(kv.bytes_for(context, _policy_module.ollama_num_parallel()) / MB)
        model_mb = int((model.size_bytes or 0) / MB)
        needed = model_mb + kv_mb + FIT_MARGIN_MB
        gpu = await self.gpu()
        cost = self._cost_model(model, kv, cache, gpu) if model.size_bytes else None
        if cost is not None and cost.source == "calibrated":
            # Measured on this machine: the calibrated size plus what the runtime needs beyond it
            needed = int(cost.size_mb(context) + (cost.overhead_mb if cost.overhead_mb is not None else FIT_MARGIN_MB))
        extra = cost.describe() if cost is not None else {}
        if not gpu.available:
            return {"fits": None, "needed_mb": needed, "kv_cache_mb": kv_mb, "available_mb": None, "kv_cache_type": cache,
                    **extra}
        running = await self._running_entry(model.name)
        available = gpu.free_mb + int(await self._own_vram_mb(model, running, gpu))
        return {"fits": needed <= available, "needed_mb": needed, "kv_cache_mb": kv_mb, "available_mb": available,
                "kv_cache_type": cache, **extra}

    async def gpu(self, fresh: bool = False) -> GpuMemory:
        """GPU memory (cached a few seconds; fresh: asked now). A cache time in the future pins the value (tests)."""
        cached = self._gpu_cache
        if cached and (cached[0] > time.time() or (not fresh and time.time() - cached[0] < GPU_QUERY_CACHE_S)):
            return cached[1]
        memory = await query_gpu_memory()
        self._gpu_cache = (time.time(), memory)
        return memory

    # ------------------------------------------------------------------ #
    # Measurements and model details
    # ------------------------------------------------------------------ #

    def record_prefill(self, model_name: str, tokens: int, seconds: float) -> None:
        """Prefill speed of a real call (Ollama prompt_eval_count / prompt_eval_duration): moving average."""
        if tokens < MIN_PREFILL_SAMPLE_TOKENS or not seconds or seconds <= 0:
            return
        rate = tokens / seconds
        previous = self._prefill_tps.get(model_name)
        self._prefill_tps[model_name] = rate if previous is None else 0.7 * previous + 0.3 * rate

    def prefill_speed(self, model_name: str) -> float | None:
        """The prefill speed measured on this engine run's real calls of the model (tokens/s; None = not yet)."""
        return self._prefill_tps.get(model_name)

    async def _model_details(self, name: str) -> dict:
        """model_info and the K/V widths of the attention layers (/api/show, cached; {} when not available)."""
        cached = self._details.get(name)
        if cached and time.monotonic() - cached[0] < DETAILS_CACHE_S:
            return cached[1]
        show = getattr(self._client, "show_model", None)
        details: dict = {}
        if show is not None:
            try:
                shown = await show(name)
                details = {"model_info": shown.get("model_info") or {},
                           "attention_widths": attention_widths_from_tensors(shown.get("tensors"))}
            except Exception as exc:
                logger.debug("Details of %s not available for the context plan: %s", name, exc)
        self._details[name] = (time.monotonic(), details)
        return details

    def _vram_reserve_mb(self, gpu: GpuMemory) -> float:
        if self.policy.vram_reserve_mb > 0:
            return self.policy.vram_reserve_mb
        return FIT_MARGIN_MB + gpu.total_mb * AUTO_VRAM_RESERVE_RATIO

    async def _adaptive_plan(self, model: ModelInfo, min_ctx: int, loaded: dict | None,
                             make_room: bool = False) -> tuple[ContextPlan, dict]:
        """The adaptive context for a fresh load (loaded: its /api/ps entry if re-decided; make_room: planner_yield)."""
        details = await self._model_details(model.name)
        info = details.get("model_info") or {}
        cache_type = _policy_module.ollama_kv_cache_type()
        kv = kv_layout(info, cache_type, details.get("attention_widths"))
        billions = parameter_billions(model)
        native = model.context_length or 0
        cap = quality_cap(billions, self.policy.quality_caps)
        weights_mb = (model.size_bytes or 0) / MB
        gpu = await self.gpu()
        # Memory cost of the context: calibrated on this machine when a load was measured, else the analytic estimate
        # (more cautious for the architectures it knows least: see context_calibration.UNCALIBRATED_HYBRID_FACTOR)
        cost = self._cost_model(model, kv, cache_type, gpu)
        self._costs[model.name] = cost
        size_fn = cost.size_mb if cost.source == "calibrated" else None
        plan_kv = kv
        if size_fn is None and self._uncertain_architecture(info, kv):
            plan_kv = replace(kv, global_bytes_per_token=kv.global_bytes_per_token / UNCALIBRATED_HYBRID_FACTOR,
                              window_bytes_per_token=kv.window_bytes_per_token / UNCALIBRATED_HYBRID_FACTOR)
        gpu_budget = None
        companions = others = 0.0
        if gpu.available:
            own = await self._own_vram_mb(model, loaded, gpu)
            reserve = cost.overhead_mb if cost.overhead_mb is not None else self._vram_reserve_mb(gpu)
            gpu_budget = gpu.free_mb + own - reserve
            running = await self._safe_running()
            if self.policy.embedding_device != "cpu":
                companions = await self._companions_mb(model.name, running)
            gpu_budget -= companions
            others_vram = {str(entry.get("name") or entry.get("model")): int((entry.get("size_vram") or 0) / MB)
                           for entry in running if model.name not in (entry.get("name"), entry.get("model"))}
            others = sum(others_vram.values())
            if others and gpu_layers_for(minimum_context(), weights_mb=weights_mb, layers=kv.layers, kv=plan_kv,
                                         budget_mb=gpu_budget, size_fn=size_fn) <= kv.layers:
                # It does not fit beside the loaded models: Ollama evicts them (idle) to load it, so their VRAM counts
                gpu_budget, others = gpu_budget + others, 0
            if loaded is None:
                # The free VRAM before this load: what the measurement of the load is compared with
                self._load_budget[model.name] = {"free_mb": gpu.free_mb, "others": others_vram, "t": time.time()}
        ram = self.ram() or {}
        ram_budget = None
        if ram.get("available_mb"):
            own_ram = int((((loaded or {}).get("size") or 0) - ((loaded or {}).get("size_vram") or 0)) / MB)
            ram_budget = ram["available_mb"] + own_ram - max(RAM_RESERVE_MB, ram.get("total_mb", 0) * RAM_RESERVE_RATIO)
        prefill = self._prefill_tps.get(model.name)
        if prefill is None and billions:
            active = billions * active_share(info)
            prefill = CPU_PREFILL_TOKENS_PER_S_PER_B / max(active, 0.1)
        def planned(budget):
            return plan_context(weights_mb=weights_mb, kv=plan_kv, native=native, cap=cap, floor=minimum_context(),
                                min_ctx=min_ctx, gpu_budget_mb=budget, ram_budget_mb=ram_budget, prefill_tps=prefill,
                                max_reread_s=self.policy.cpu_max_reread_s, parallel=_policy_module.ollama_num_parallel(),
                                billions=billions, size_fn=size_fn, measured_tps=self._prefill_tps.get(model.name),
                                gpu_max_reread_s=self.policy.max_reread_s, whole_on_gpu=self.policy.whole_on_gpu,
                                whole_ceiling=self._whole_ceiling.get(model.name, 0) if self.policy.whole_on_gpu else 0,
                                within_memory=self.policy.within_memory)
        plan = planned(gpu_budget)
        if make_room and gpu_budget is not None and await planner_yield(self, model, plan, planned, gpu_budget):
            return await self._adaptive_plan(model, min_ctx, loaded)          # planned again from the freed VRAM
        if companions and self.policy.embedding_device == "auto" and ((plan.gpu_layers or 0) < plan.total_layers
                                                                       or plan.limit == "prompt"):
            # Keeping the embedding model's VRAM free would push layers to the CPU or leave less context than the
            # prompt needs: the VRAM goes to this model, the embedding model runs on the CPU while it is tight
            plan = planned(gpu_budget + companions)
            logger.info("Context of %s planned without room for the embedding model (%d MB): it runs on the CPU "
                        "while the VRAM is tight", model.name, companions)
            companions = 0
        reclaimable = getattr(self.yarn_backend, "reclaimable_vram_mb", None)      # an idle server of another model
        spare = others + companions + (int(reclaimable(model.name) or 0) if callable(reclaimable) else 0)
        self._note_allowance(model, plan, planned(gpu_budget + spare) if spare and gpu_budget is not None else plan)
        plan.kv_mb = int(kv.bytes_for(plan.num_ctx, _policy_module.ollama_num_parallel()) / MB)    # the real cache, not the margin
        self._whole_fit[model.name] = plan.whole_ctx       # the hold drops its headroom for a model that fits whole
        return plan, info

    async def _companions_mb(self, name: str, running: list[dict]) -> float:
        """VRAM to keep for the companion models that are not loaded now (see ContextPolicy.companions)."""
        loaded = {entry.get("name") for entry in running} | {entry.get("model") for entry in running}
        missing = [c for c in self.policy.companions if c != name and c not in loaded
                   and f"{c}:latest" not in loaded]
        list_models = getattr(self._client, "list_models", None)
        if not missing or list_models is None:
            return 0.0
        try:
            sizes = {m.get("name"): m.get("size") or 0 for m in await list_models()}
        except Exception:
            return 0.0
        return sum((sizes.get(c) or sizes.get(f"{c}:latest") or 0) / MB * 1.1 for c in missing)

    # ------------------------------------------------------------------ #
    # The decision
    # ------------------------------------------------------------------ #

    async def options_for(self, model: ModelInfo, requested_ctx: int, min_ctx: int = 0) -> dict:
        """
        Ollama options (num_ctx, possibly num_gpu) for the next call to the model.
        min_ctx: indispensable context (prompt + tool definitions + room to work): if the
        decided context is smaller Ollama WOULD TRUNCATE the beginning of the prompt, so it is raised.
        While the model stays loaded the context does not change (unless min_ctx does not fit); inside a running turn
        it never shrinks either (turn_context_pin.py), nor between turns while it stays loaded (context_hold.py).
        """
        from engine.llm.residency.parallel_slot import turn_cap

        if getattr(model, "source", "") == "remote":
            # a remote model (engine/llm/backends/openai_compatible): no VRAM to plan, no GPU layers; the window the
            # request needs, never above the model's own (the turn pin still keeps it from shrinking in a turn)
            native, wanted = int(model.context_length or 0), max(int(requested_ctx or 0), int(min_ctx or 0))
            return await self._turn_pinned(model.name, {"num_ctx": min(wanted, native) if native else wanted})
        cap = turn_cap()            # 3a: a light turn in a parallel slot never grows the busy model (a reload)
        if cap:                     # _decide_options scales the need by the model's token factor: capped after it
            min_ctx = min(min_ctx, int(cap / max(1.0, token_factor(model.name))))
        self._note_need(model.name, min_ctx)
        # a manual choice just changed, or a measured re-decision of a split load: what the hold allows (context_hold.py)
        measured = bool(self._recalibrating.get(model.name))
        redecided = model.name in self._redecide and not measured
        options = await self._pinned(model.name, await self._decide_options(model, requested_ctx, min_ctx))
        options = await self._held(model, options, redecided, measured)     # one context while loaded
        backend = self.yarn_backend
        if cap and options.get("num_ctx", 0) > cap and getattr(backend, "served_pool", None) is not None \
                and backend.served_pool(model.name) is not None:
            # CarlEgid's llama-server: a smaller request context keeps the server; the slot's share is the cap
            options = {**options, "num_ctx": cap}
        return options

    def history_ceiling(self, model: ModelInfo, within_memory: bool = True) -> int:
        """
        The largest context a chat's history grows to before it is compacted (performance.grow_before_compaction, the
        owner 2026-11-21): the recommended maximum of the model's size (ollama.context_caps: <=14B 64k, larger 128k),
        never above the model's own maximum (or its YaRN extension), nor above what the memory allows it (within_memory:
        MemoryAllowanceMixin). 0 = off: the loaded context is the budget.
        """
        if not self.policy.grow_history:
            return 0
        native = int(model.context_length or 0)
        yarn = self._active_yarn(model.name)
        native = native * yarn.factor if yarn and native else native
        cap = quality_cap(parameter_billions(model), self.policy.quality_caps)
        cap = min(cap, native) if native else cap
        allowed = self.memory_allowance(model) if within_memory else 0
        return min(cap, allowed) if allowed else cap

    async def _decide_options(self, model: ModelInfo, requested_ctx: int, min_ctx: int = 0) -> dict:
        """The options of the next call as decided for this call alone (options_for adds the turn pin)."""
        native = model.context_length or 0
        factor = token_factor(model.name)
        if factor > 1.0 and min_ctx:
            # The real prompts of this model were seen larger than their estimate (H15): the need grows with them
            min_ctx = int(math.ceil(min_ctx * factor))
        needed = min_ctx
        yarn = self._active_yarn(model.name)
        cap = native * yarn.factor if yarn else native
        min_ctx = min(min_ctx, cap) if cap else min_ctx
        override = self.context_override(model.name)
        redecide = model.name in self._redecide
        self._redecide.discard(model.name)
        recalibrating = self._recalibrating.pop(model.name, False)     # a measured re-decision: never a larger context
        self._min_ctx[model.name] = min_ctx
        if yarn and not redecide:
            decided = self._decisions.get(model.name)
            if decided and decided.get("num_ctx", 0) >= min_ctx:
                return dict(decided)                   # served by llama-server: stable like a loaded model
            redecide = True                            # it must grow: decided again (the server restarts once)
        loaded = await self._running_entry(model.name)
        running = None if redecide else loaded          # a changed choice: decided again as for a fresh load
        if running is not None:
            decided = self._decisions.get(model.name)
            # The context the model is loaded with: reported by Ollama (also after a restart of the engine),
            # otherwise the one decided here
            reported = int(running.get("context_length") or 0)
            loaded_ctx = reported or (decided or {}).get("num_ctx")
            target = self._reload_to.get(model.name)
            if target and loaded_ctx != target:
                loaded_ctx = target                     # decided again while loaded: Ollama reloads it at the next call
            elif target:
                self._reload_to.pop(model.name, None)
            if loaded_ctx:
                options = dict(decided) if decided else self._base_options()
                options["num_ctx"] = loaded_ctx
                if loaded_ctx < min_ctx:
                    ceiling = self.history_ceiling(model)       # the headroom stops at the recommended maximum
                    options["num_ctx"] = self._grown(loaded_ctx, min_ctx, min(cap, max(ceiling, round_context(min_ctx)))
                                                     if ceiling else cap, whole=self._whole_limit(model.name))
                    logger.info("Context of %s raised from %d to %d: prompt and tools do not fit", model.name,
                                loaded_ctx, options["num_ctx"])
                    self._remember(model.name, options["num_ctx"], "prompt")
                    # Pinned until Ollama reports the reload: a call that still sees the old context (cached /api/ps,
                    # another chat with a shorter prompt) must not send it and reload the model back (ping-pong)
                    if reported != options["num_ctx"]:
                        self._reload_to[model.name] = options["num_ctx"]
                elif model.name not in self._plans or self._plans[model.name].get("num_ctx") != loaded_ctx:
                    self._remember(model.name, loaded_ctx, "loaded")
                self._decisions[model.name] = options
                if reported == options["num_ctx"]:
                    # Measured now; a re-decision it calls for waits for the next turn (prompt-cache contract)
                    await self._observe(model, running)
                return dict(options)

        # Not loaded: decision for the next load, from the free memory and the needs of the prompt
        options = self._base_options()
        adaptive = self.policy.adaptive and bool(model.size_bytes)
        plan, info = (await self._adaptive_plan(model, min_ctx, loaded if redecide else None, make_room=True)) \
            if adaptive else (None, {})
        if override is not None:
            # Manual choice of the model menu: used as it is (never below what the prompt needs)
            options["num_ctx"] = max(self.override_tokens(override, native, requested_ctx), min_ctx)
            limit = "manual" if options["num_ctx"] > min_ctx or override == "max" else "prompt"
            wanted = max(needed, int(override) if override != "max" else 0)
            if not await self._apply_yarn(model, options, plan, info, wanted):
                self._remember(model.name, options["num_ctx"], limit, plan=plan)
            self._decide_while_loaded(model.name, loaded if redecide else None, options["num_ctx"])
            self._decisions[model.name] = options
            return dict(options)
        if plan is not None:
            options["num_ctx"] = plan.num_ctx
            loaded_ctx = int((loaded or {}).get("context_length") or 0)
            barely_smaller = (self.policy.whole_on_gpu and plan.num_ctx > plan.whole_ctx
                              and plan.num_ctx > loaded_ctx * WORTH_A_RELOAD)       # still split: not worth a reload
            if recalibrating and loaded_ctx and min_ctx <= loaded_ctx and (loaded_ctx <= plan.num_ctx or barely_smaller):
                # Nothing smaller fits the prompt and the GPU: the load stays as it is (no reload)
                self._remember(model.name, loaded_ctx, "loaded")
                self._decide_while_loaded(model.name, None, loaded_ctx)
                self._decisions[model.name] = {**options, "num_ctx": loaded_ctx}
                return dict(self._decisions[model.name])
            if not await self._apply_yarn(model, options, plan, info, needed):
                limit = plan.limit
                calibrated = self._costs.get(model.name) and self._costs[model.name].source == "calibrated"
                if limit == "vram" and calibrated and plan.gpu_layers == plan.total_layers:
                    limit = "measured"                  # the whole model on the GPU, by the measured cost
                self._remember(model.name, plan.num_ctx, limit, plan=plan)
                cost = self._costs.get(model.name)
                logger.info("Context of %s: %d tokens (%s; memory allows %d, KV cache %d MB, cost %s %.1f KB/token)",
                            model.name, plan.num_ctx, limit, plan.memory_ctx, plan.kv_mb,
                            cost.source if cost else "?", (cost.bytes_per_token / 1024) if cost else 0)
            self._decide_while_loaded(model.name, loaded if redecide else None, options["num_ctx"])
            self._decisions[model.name] = options
            return dict(options)
        # Not adaptive (disabled, or the size of the model is unknown): the configured context
        options["num_ctx"] = requested_ctx
        limit = "configured"
        gpu = await self.gpu()
        if gpu.available and model.size_bytes:
            model_mb = model.size_bytes / MB
            minimum = max(minimum_context(), min_ctx)
            # A model being re-decided while loaded: the VRAM it holds is available to its new load
            free_mb = gpu.free_mb + int(((loaded or {}).get("size_vram") or 0) / MB) if redecide else gpu.free_mb
            if free_mb < model_mb * LOW_VRAM_RATIO and requested_ctx > minimum:
                options["num_ctx"], limit = minimum, "floor"
                logger.info("Free VRAM %d MB for %s (%.0f MB): context reduced to %d to keep more layers on the GPU",
                            free_mb, model.name, model_mb, minimum)
        if min_ctx and options["num_ctx"] < round_context(min_ctx * HEADROOM_RATIO):
            # Close to the limit: some headroom, so that a growing prompt does not force a reload soon
            options["num_ctx"] = round_context(min_ctx * HEADROOM_RATIO)
            if cap:
                options["num_ctx"] = max(min(options["num_ctx"], cap), min_ctx)
            limit = "prompt"
        self._remember(model.name, options["num_ctx"], limit)
        self._decisions[model.name] = options
        return dict(options)

    def _decide_while_loaded(self, name: str, loaded: dict | None, num_ctx: int) -> None:
        """A context decided again while the model is loaded with another one: kept until Ollama has reloaded it."""
        if loaded is not None and int(loaded.get("context_length") or 0) not in (0, num_ctx):
            self._reload_to[name] = num_ctx
        else:
            self._reload_to.pop(name, None)
    def _remember(self, name: str, num_ctx: int, limit: str, plan: ContextPlan | None = None, note: str = "") -> None:
        params = dict(plan.params) if plan is not None and limit == plan.limit else {}
        reason = _reason(limit, **params) if limit != "yarn" else note
        entry = {"num_ctx": num_ctx, "limit": limit, "reason": str(reason), **localization_fields(reason, "reason_")}
        if plan is not None:
            entry.update(memory_ctx=plan.memory_ctx, kv_cache_mb=plan.kv_mb, gpu_layers=plan.gpu_layers,
                         total_layers=plan.total_layers)
        cost = self._costs.get(name)
        if cost is not None:
            entry.update(cost.describe())           # "calibrated" (measured here) or "estimated", KB per token
        if note and limit != "yarn":
            entry.update(note=str(note), **localization_fields(note, "note_"))
        yarn = self._yarn.get(name)
        if yarn is not None and limit == "yarn":
            entry["yarn"] = {"factor": yarn.factor, "native": yarn.native}
        self._plans[name] = entry

    def context_decisions(self) -> dict[str, dict]:
        """Context chosen for each model and why (model menu, resources panel)."""
        return {name: dict(entry) for name, entry in self._plans.items()}

    def _base_options(self) -> dict:
        options: dict = {}
        if isinstance(self._gpu_layers, int) or str(self._gpu_layers).isdigit():
            options["num_gpu"] = int(self._gpu_layers)
        return options

    @staticmethod
    def _grown(current: int, min_ctx: int, cap: int, whole: int = 0) -> int:
        """
        New context of a loaded model whose prompt does not fit: one big jump (one reload, then stable).
        whole: the largest context known to keep the whole model on the GPU (0 = none known, or the rule is off). The
        jump's headroom never takes the model past it; a need beyond it gets the need itself, so the fewest layers go
        to the CPU (live 2026-12-14, coding rematch: 20480 -> 36864 -> 40960 put 1-2 of the 9B's 33 layers on the CPU
        while its largest prompt was 18k and 32768 fits whole on the 8 GB card).
        """
        grown = max(round_context(min_ctx * HEADROOM_RATIO), round_context(current * GROWTH_RATIO))
        if whole:
            grown = min(grown, max(whole, round_context(min_ctx)))
        return max(min(grown, cap), min_ctx) if cap else grown

    def _whole_limit(self, name: str) -> int:
        """The largest context known to keep the model whole on the GPU: the ceiling measured on this machine, else
        the larger of its last plan's estimate and its largest load seen whole (0 = none, or
        ollama.context_whole_on_gpu off). A limit below the minimum context means none (a model that is never whole:
        it keeps the headroom, fewer reloads), as in plan_context."""
        if not getattr(self.policy, "whole_on_gpu", False):
            return 0
        seen = self._whole_seen.get(name)
        limit = int(self._whole_ceiling.get(name) or 0) or max(int(self._whole_fit.get(name) or 0),
                                                               int(seen[0]) if seen else 0)
        return limit if limit >= minimum_context() else 0

    async def _running_entry(self, name: str) -> dict | None:
        """The /api/ps entry of the model if it is loaded (None if it is not)."""
        for running in await self._safe_running():
            if name in (running.get("name"), running.get("model")):
                return running
        return None

    async def _safe_running(self) -> list[dict]:
        if self._running_cache and time.monotonic() - self._running_cache[0] < _policy_module.RUNNING_CACHE_S:
            return self._running_cache[1]
        try:
            running = await self._client.list_running()
        except Exception:
            # Ollama busy or briefly unreachable: the last answer (a loaded model is not "unloaded" by an error)
            return self._running_cache[1] if self._running_cache else []
        self._running_cache = (time.monotonic(), running)
        return running

    async def resources(self) -> dict:
        """State of the resources for the interface."""
        gpu = await self.gpu()
        models = []
        for running in await self._safe_running():
            size = running.get("size") or 0
            in_vram = running.get("size_vram") or 0
            gpu_share = round(100 * in_vram / size) if size else 0
            plan = self._plans.get(running.get("name")) or {}
            models.append({
                "name": running.get("name"), "size_mb": size // MB, "vram_mb": in_vram // MB,
                "gpu_percent": gpu_share, "cpu_percent": 100 - gpu_share,
                "context": running.get("context_length") or (self._decisions.get(running.get("name")) or {}).get("num_ctx"),
                "context_reason": plan.get("reason"), "context_reason_key": plan.get("reason_key"),
                "context_reason_params": plan.get("reason_params"),
                "context_cost": plan.get("cost_source"), "context_cost_kb_per_token": plan.get("cost_kb_per_token"),
                "context_note": plan.get("note"), "context_note_key": plan.get("note_key"),
                "context_note_params": plan.get("note_params"),
            })
        for name, decision in self._yarn.items():
            if not any(entry["name"] == name for entry in models):
                plan = self._plans.get(name) or {}
                models.append({"name": name, "backend": "llama-server", "context": decision.num_ctx,
                               "context_reason": plan.get("reason"), "context_reason_key": plan.get("reason_key"),
                               "context_reason_params": plan.get("reason_params"),
                               "size_mb": 0, "vram_mb": 0, "gpu_percent": 100, "cpu_percent": 0})
        return {
            "kv_cache": _policy_module.ollama_kv_cache_type(),
            "gpu": {"available": gpu.available, "total_mb": gpu.total_mb, "used_mb": gpu.used_mb, "free_mb": gpu.free_mb},
            "ram": self.ram() or {},
            "models": models,
        }
