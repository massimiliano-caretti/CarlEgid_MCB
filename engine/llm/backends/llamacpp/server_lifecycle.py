"""
The llama-server process of the llama.cpp backend (a mixin of LlamaCppBackend, backend.py): kept when a request fits,
started with the planned arguments, watched, stopped, its crashes recorded.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING



from engine.llm.backends.llamacpp.common import (MB, BackendBusy, BackendUnavailable, GpuOutOfMemory,
                                                ModelIncompatible, logger)
from engine.llm.backends.llamacpp.gpu_fit import plan_args
from engine.llm.backends.llamacpp.kv_pool import KvPool, pool_for
from engine.llm.backends.llamacpp.server_args import (build_server_args, free_port)
from engine.llm.backends.llamacpp.process import (
    CRASH_WINDOW_S,
    MAX_CRASHES,
)
from engine.llm.backends.llamacpp import process as _process_module   # patched names: read at call time
from engine.llm.backends.llamacpp.turn_context import speed_context
from engine.llm.backends.llamacpp.profile import plan_cpu_moe
from engine.llm.backends.llamacpp.moe_placement import describe
from engine.llm.backends.llamacpp.local_models import LocalModel, local_args
from engine.llm.speeds.store import machine_key

if TYPE_CHECKING:
    pass

CRASH_POLLS, CRASH_POLL_S = 10, 0.2      # a request failed: its server's exit is waited for at most 2 s


class ServerLifecycleMixin:
    def _for_speed(self, model: str) -> bool:
        """llamacpp.context_for_speed (on by default): a MoE's context follows the request, not the planner's maximum."""
        return bool(getattr(self._settings, "context_for_speed", True)) and not self._yarn.get(model) \
            and not int(getattr(self._settings, "context", 0) or 0)

    @staticmethod
    def _need(model: str, messages: list[dict], tools, think, options: dict | None) -> int:
        """Tokens the request needs in the context: its prompt (estimate corrected per model) + the reply room."""
        from engine.llm.context import call_context
        from engine.llm.context.context_builder import scaled_tokens

        prompt = scaled_tokens(call_context.estimated_prompt_tokens(messages or [], tools), model)
        return int(prompt + call_context.reply_tokens(dict(options or {}), think))

    async def _ensure_server(self, model: str, requested_context: int, need: int = 0) -> str:
        """
        Base URL of a ready server for the model (starting or restarting it if needed). need: tokens the request needs
        (context_for_speed): a running server whose context holds them is kept, whatever the planner asked.
        """
        wanted = need if need and self._for_speed(model) else requested_context
        if getattr(self, "growth_predictor", None) is not None:   # engines.predict_context_growth: the chat's growth measured
            self._note_chat_need(model, need)
        async with self._lock:
            # RT-9 engines.llamacpp_router (router_host.py): llama.cpp's router serves it when it can (None: as before)
            if getattr(self, "router", None) is not None and (url := await self.router.ensure(model, wanted)):
                return url
            server = self._server
            if server and server.model == model and server.context >= wanted:
                if server.alive:
                    return server.base_url
                self._record_crash(model)
                logger.warning("llama-server for %s exited unexpectedly: restarting it", model)
                self._server = None
            elif server:
                if self._active:            # another model / larger context while a request is running: not now
                    raise BackendBusy("llama-server is busy with another request")
                if server.model == model:   # larger context: the slot's prompt cache crosses the restart
                    return await self._restart_with_slot(model, requested_context, need)
                await self._stop_server(keep=True)    # another model: RT-7 may keep this one's slot (slot_keep.py)
            base_url = await self._start_server(model, requested_context, need)
            if getattr(self, "slot_keeper", None) is not None:   # RT-7: the slot kept at this model's last stop
                await self.slot_keeper.restore(self._server)
            return base_url

    async def _request_crashed(self, model: str) -> bool:
        """A request to the server of `model` failed and its process is gone (not out of memory: _request_oom): True,
        so the caller sends it once more and _ensure_server starts a new server (25 November 2026: the 27B's
        server dropped the connection at its first prompt and the turn ended in an error). Waits briefly for the exit."""
        server = self._server
        if server is None or server.model != model:
            return False
        for _ in range(CRASH_POLLS):
            if not server.alive:
                logger.warning("llama-server for %s died during a request: the request is sent once more", model)
                return True
            await asyncio.sleep(CRASH_POLL_S)
        return False

    async def _start_server(self, model: str, requested_context: int, need: int = 0) -> str:
        self._starting = True                             # holds_gpu(): the embedding model stays off the GPU
        self._start_task = asyncio.current_task()         # it holds the lock: unload() must not wait for it
        try:
            return await self._start_server_now(model, requested_context, need)
        finally:
            self._starting, self._start_task = False, None

    async def _start_server_now(self, model: str, requested_context: int, need: int = 0) -> str:
        binary = self.binary()
        if not binary:
            raise BackendUnavailable("llama-server binary not found")
        if not getattr(self, "_orphans_reaped", False):      # once per engine: servers an earlier engine left running
            self._orphans_reaped = True                       # hold GPU memory this plan would count as taken
            from engine.llm.backends.llamacpp import orphans
            await asyncio.to_thread(orphans.reap, self._data_dir / "llamacpp_slots")
            await asyncio.to_thread(orphans.drop_kept_slots, self._data_dir / "llamacpp_slots",   # RT-7 (slot_keep.py)
                                    getattr(self, "slot_keeper", None) is not None)
        if getattr(self, "small_models_give_way", None) is not None:   # RT-7: the small models beside leave the GPU
            await self.small_models_give_way()
        profile = await self.profile(model)
        own = self.local_model(model)                     # llamacpp.local_models: a GGUF without Ollama
        yarn = self._yarn.get(model)
        if not profile.gguf_path or not os.access(profile.gguf_path, os.R_OK):
            raise BackendUnavailable("model not applicable (GGUF not readable)")
        local = own or self._dense_opt_in(model, profile, yarn)
        if not profile.is_moe and not yarn and local is None:
            raise BackendUnavailable("model not applicable (not MoE)")
        tuner = getattr(self, "param_tuner", None)        # RT-9 engines.param_autocalibration: the last good options
        if tuner is not None:
            await tuner.prepare(self, model, binary, profile.gguf_path)
        context = self._context_for(profile, max(requested_context, need) if local else requested_context)
        features = await self.features(binary)
        pool = self.kv_pool(features)
        if yarn and not features.has("--rope-scaling"):
            raise BackendUnavailable("this llama-server has no --rope-scaling option (YaRN)")
        # Planned first, the VRAM of Ollama's own copy counted as free (it is freed only when the server WILL start):
        # unloading it before a plan that then falls back to Ollama made every call reload the model there (review
        # 2026-10-29, measured: unload, fallback, reload at each step); the verdict is kept for CRASH_WINDOW_S
        copy_mb = await self._own_ollama_vram_mb(model)      # another program's copy stays: not counted as free
        gpu = await self._gpu()
        if not gpu.available and own is None:         # a local model has no other place to run: on the CPU
            raise BackendUnavailable("no GPU detected")   # (an opted-in Ollama model goes back to Ollama)
        cpu_layers = self._manual_cpu_moe(profile) if profile.is_moe else 0
        others_mb, gpu_layers, fit_run, others = 0, None, None, None
        planned_mb = gpu.free_mb + copy_mb                 # the VRAM the expert plan counted (the op offload's too)
        # The speculation of this start before the plan: the drafter rule may leave a drafter out (engine/llm/speeds/
        # drafter_gain.py), and a draft file the start loads holds VRAM the experts cannot have (its weights and
        # buffers, gpu_fit.draft_gpu_bytes: 1,466 MiB measured for Inkling-2-Mini's DFlash2 at 16k)
        machine = machine_key(int(getattr(gpu, "total_mb", 0) or 0))
        if getattr(self, "slot_planner", None) is not None:   # RT-9 engines.adaptive_parallel: the measured headroom
            pool = self.slot_planner.pool(self, model, pool, features, context, machine, gpu.total_mb)
        speculation = self._local_speculation(local, features) if local else await self.speculation(features)
        speculation, spec_kind = self._speculation_for_turn(speculation, model, machine)   # INF-6, the drafter rule
        draft_mb = -(-await self._speculation_bytes(speculation, pool.total(context)) // MB)
        if local is not None and not profile.is_moe:     # dense: the GPU plan from the free VRAM (local_gpu.py)
            fit_run, others, others_mb = await self._local_gpu_plan(local, profile, context, gpu, features, binary,
                                                                    speculation)
        elif cpu_layers is None:
            growth = self._turn_growth(model, need) if (for_speed := bool(need and self._for_speed(model))) else 0
            # RT-7 engines.predict_context_growth: the chat's next turns first, the plan without them when they do not fit
            growths = tuple(dict.fromkeys((max(growth, self._predicted_growth(model)), growth))) if for_speed else ()
            # P3-13: every slot has its own KV cache; llamacpp.kv_unified: one pool of context + the light reserve
            slots = 1 if pool.unified else pool.slots
            def plan(free_mb: int, total_mb: int) -> tuple[int, int | None]:
                reserve = self._reserve_mb(total_mb) + draft_mb   # the drafter's VRAM is not the experts'
                if for_speed:
                    for extra in growths:
                        chosen, layers = speed_context(profile, free_mb, need * slots, context * slots,
                                                       self._cache_type(model), reserve, growth=extra * slots,
                                                       floor=self._turn_floor(model) * slots, pool_extra=pool.extra)
                        if layers is not None:
                            break
                    return chosen // slots, layers                # the context of one request (one slot)
                return context, plan_cpu_moe(profile, free_mb, pool.total(context), self._cache_type(model), reserve)
            planned_context, cpu_layers = plan(gpu.free_mb + copy_mb, gpu.total_mb)
            if cpu_layers is None:
                # Other Ollama models hold the VRAM attention needs: freed only when the plan fits without them
                others_mb = max(0, await self._own_ollama_vram_mb() - copy_mb)      # CarlEgid's own only
                if others_mb:
                    planned_mb += others_mb
                    planned_context, cpu_layers = plan(planned_mb, gpu.total_mb)
            if cpu_layers is None and draft_mb:               # attention, KV and drafter do not fit: no drafter
                logger.warning("The drafter of %s (%d MB) does not fit beside attention and the KV cache: this start "
                               "goes without it", model, draft_mb)
                speculation, draft_mb, self._speculation_why = [], 0, "the drafter does not fit in the VRAM"
                planned_context, cpu_layers = plan(planned_mb, gpu.total_mb)
            context = planned_context
        if tuner is not None and profile.is_moe and cpu_layers:   # RT-9: the set's split of the experts
            cpu_layers = tuner.cpu_layers(model, cpu_layers, profile.block_count)
        if yarn:
            if cpu_layers is None:
                self._not_applicable(model)
                raise BackendUnavailable("attention and KV cache of the extended context do not fit in the VRAM")
        elif cpu_layers is None:                             # a local MoE model: no Ollama to fall back on
            raise BackendUnavailable(f"attention and KV cache do not fit in the free GPU memory ({gpu.free_mb} MB "
                                     "free): another program is using the GPU; close it or choose a smaller context")
        elif not cpu_layers and local is None:
            self._not_applicable(model)
            raise BackendUnavailable("the model fits in VRAM or attention does not fit: Ollama is used")
        if others_mb:
            await self._unload_ollama_models(others)
        elif copy_mb:
            await self._ollama.unload_model(model)
            for _ in range(20):                       # the VRAM is freed shortly after the request
                if not await self._ollama_vram_mb(model):
                    break
                await asyncio.sleep(0.5)
        gpu = await self._gpu()
        host = "127.0.0.1"
        slot_dir = self._data_dir / "llamacpp_slots"
        slot_dir.mkdir(parents=True, exist_ok=True)
        from engine.llm.backends.llamacpp.switches import switch_args   # UNS-17: [] with the default switches

        switches = switch_args(self._settings, features, local)
        offload = self._op_offload_args(features, profile, cpu_layers or 0, planned_mb - draft_mb, pool.total(context),
                                        model, gpu.total_mb) if profile.is_moe else []
        # STR-2: several NVIDIA cards share the layers by their free VRAM (gpu_split.py); [] with one card
        split, split_env = await self._split(features, bool(fit_run and fit_run.plan.fit))
        hand = list(getattr(self._settings, "extra_args", None) or [])
        # RT-8 (engines.native_suspend): --sleep-idle-seconds at its idle limit, when the build lists it ([] = off)
        sleeper = getattr(self, "native_sleep", None)
        sleep = sleeper.start_args(self, features, model, hand) if sleeper is not None else []
        tuned = tuner.extra_args(model, features) if tuner is not None else []   # RT-9: -b, -sm, -fa off
        extra = ((local_args(local, features, self._chat_template_file(model, local)) if local else []) + switches
                 + offload + split + sleep + tuned + hand)   # hand-written last
        # P3-17: -t / -tb / -ub of this start (the user's llamacpp.threads when the calibration is off)
        choice = await self._calibration_choice(model, features, binary, cpu_layers, gpu.total_mb)
        flash = bool(getattr(self._settings, "flash_attn", True))
        if tuner is not None:                              # RT-9: the set's -t / -tb / -ub and flash attention
            choice, flash = tuner.choice(model, choice), tuner.flash(model, flash)

        def launch(tune) -> "_process_module.LlamaServerProcess":
            port = int(getattr(self._settings, "port", 0) or 0) or free_port(host)
            args = build_server_args(
                binary, profile, host=host, port=port, context=context, cpu_moe_layers=cpu_layers,
                features=features, cache_type=self._cache_type(model),
                flash_attn=flash, parallel=pool.slots,
                threads=tune.config.threads, slot_dir=str(slot_dir),
                extra_args=extra, yarn=yarn, speculation=speculation, pool=pool,
                threads_batch=tune.config.threads_batch, ubatch=tune.config.ubatch, gpu_layers=gpu_layers,
                gpu_args=plan_args(fit_run.plan, features) if fit_run else None)
            process = _process_module.LlamaServerProcess(args, self._data_dir / "llamacpp-server.log", host, port,
                                                         model, context, cpu_layers)
            process.adapters_loaded = "--lora" in extra
            process.gpu_layers = None if fit_run is None or fit_run.plan.fit else fit_run.plan.layers
            process.gpu_fit = fit_run
            process.projector = "--mmproj" in switches          # images reach this server (openai_bridge.py)
            if split_env:                                          # the cards in nvidia-smi's order (gpu_split.py)
                process.env = {**os.environ, **split_env}
            if sleep:                                              # RT-8: it sleeps by itself after this long
                process.sleep_s = int(sleep[1])
            return process

        try:
            server = await self._launch_or_fallback(launch, choice, model, pool, gpu)
        except GpuOutOfMemory as exc:                 # once more with fewer layers (local_gpu.py), else as before
            fit_run = await self._gpu_oom_retry(local, fit_run, exc, exc.server, gpu.free_mb)
            if fit_run is None:
                raise
            gpu = await self._gpu()
            choice = self._calibration_fallback(choice, str(exc)) if choice.trial else choice
            try:
                server = await self._launch(launch(choice), choice, model, pool, gpu)
            except GpuOutOfMemory as again:          # remembered for the next start, which plans with it
                self._remember_oom(fit_run, local.name, fit_run.plan.layers, again.failed_mb)
                self._oom_layers.pop(local.name, None)
                raise
        fitted = fit_run is not None and fit_run.plan.fit
        if fitted:                                    # what llama.cpp's --fit chose (None = not printed)
            printed = await asyncio.to_thread(server.memory)
            server.gpu_layers, server.model_layers = printed.layers, printed.total_layers    # (gpu_regrow.py)
        self._mark_speculation(server, speculation, spec_kind, machine)
        self._server = server
        self._ollama.gpu.add_release_hook(self.release_gpu)
        if self._watchdog is None or self._watchdog.done():
            self._watchdog = asyncio.create_task(self._watch())
        layers = server.gpu_layers
        logger.info("llama-server ready for %s (context %d, experts of %d/%d layers in RAM%s%s%s, -ngl %s)", model,
                    context, cpu_layers, profile.block_count,
                    f": {describe(profile, cpu_layers)}" if cpu_layers and profile.layer_runs else "",
                    ", no op offload" if offload else "",
                    (f", drafter {draft_mb} MB" if draft_mb else "") + (", split over the GPUs" if split else ""),
                    f"{'?' if layers is None else layers} (llama.cpp --fit)" if fitted
                    else "all" if layers is None else layers)
        return server.base_url

    def _dense_opt_in(self, model: str, profile, yarn) -> LocalModel | None:
        """
        An Ollama model the owner opted in (llamacpp.models / Settings > Models, or the turn's engine choice) that is
        dense, not MoE: served from Ollama's own GGUF as a local model is (its GPU plan from the free VRAM, its chat
        template), measured as fast as a plain llama-server and faster than Ollama
        (docs/research/2026-11-30-serving-speed-measured.md). Before, such an opt-in did nothing. Any failure still
        falls back to Ollama: it is not in llamacpp.local_models.
        """
        if profile.is_moe or yarn or not self.opted_in(model):
            return None
        return LocalModel(name=model, gguf=profile.gguf_path)

    def _chat_template_file(self, model: str, local) -> str:
        """The owner's chat template of this alias, else of its model ("" = the GGUF's own; never breaks a start)."""
        from engine.llm.catalogue.model_overrides import ModelOverrides

        try:
            store = ModelOverrides(self._data_dir)
            return store.template_file(model) or store.template_file(local.name)
        except Exception as exc:
            logger.warning("Chat template override of %s not read: %s", model, exc)
            return ""

    async def _launch_or_fallback(self, launch, choice, model: str, pool: KvPool, gpu):
        """The start; a failed calibration trial starts again at once with the incumbent."""
        try:
            return await self._launch(launch(choice), choice, model, pool, gpu)
        except (ModelIncompatible, GpuOutOfMemory):
            raise
        except BackendUnavailable as exc:
            if not choice.trial:
                raise
            choice = self._calibration_fallback(choice, str(exc))    # the same start, with the incumbent
            return await self._launch(launch(choice), choice, model, pool, gpu)

    async def _launch(self, server, choice, model: str, pool: KvPool, gpu):
        """Starts the server and waits until it is ready; never leaves it running unowned. A failed calibration
        trial is not a crash (the caller starts again at once with the incumbent)."""
        server.kv_pool = pool                                # read by the light lane's admission (parallel_slot.py)
        server.calibration = choice
        server.free_before_mb = gpu.free_mb
        planner = getattr(self, "slot_planner", None)        # RT-9 engines.adaptive_parallel (None: as before)
        if planner is not None:
            planner.started(server)
        await self._watch_load(server, gpu)
        server.start()
        try:
            await server.wait_ready(float(getattr(self._settings, "startup_timeout_s", 300) or 300))
            await self._load_measured(server, True)
            # inside the cleanup: a Stop during the nvidia-smi probe left a ready server nobody owned (its VRAM, its port)
            server.vram_mb = await self._measured_vram_mb(gpu.free_mb)
            if planner is not None:                          # its KV and the headroom it left, for the next start
                planner.measured(server, gpu.free_mb)
        except BaseException as exc:
            self._load_failed(server, exc)                   # no await: the stop below always runs
            if isinstance(exc, Exception):
                self._throughput_failed(server, exc)
            # Never left running unowned (it holds VRAM): failed, timed out, or the request was cancelled (Stop)
            # while the server was starting. stop() sends SIGTERM before its first await, so even a second
            # cancellation leaves no orphan server.
            if isinstance(exc, ModelIncompatible):
                self._incompatible[model] = str(exc)
                logger.warning("llama-server cannot read %s: it stays on Ollama until the engine restarts (%s)",
                               model, exc)
            elif isinstance(exc, BackendUnavailable) and not choice.trial:
                self._record_crash(model)
            await server.stop()
            if isinstance(exc, GpuOutOfMemory):
                exc.server = server                          # its output tells the retry what --fit had chosen
            raise
        return server

    async def _watch_load(self, server, gpu) -> None:
        """RT-5 (engines.load_profile, on): the start measured from the page cache to its first request (load_profile.py;
        the backend's load_profile_on is set by attach_llamacpp_backend, None = off). Never fails the start."""
        on = getattr(self, "load_profile_on", None)
        if on is None or not on():
            return
        try:
            from engine.llm.engines.load_profile import LoadWatch
            from engine.llm.speeds.store import machine_key

            watch = LoadWatch("llamacpp", server.model, server.weights, log=str(server._log_file),
                              data_dir=self._data_dir, machine=machine_key(int(getattr(gpu, "total_mb", 0) or 0)))
            await asyncio.to_thread(watch.before)
            server.load_watch = watch
        except Exception as exc:
            logger.warning("Load of %s not measured: %s", server.model, exc)

    async def _load_measured(self, server, ok: bool) -> None:
        """Ready: the load's profile (off the event loop) into the live metrics and the speeds store."""
        watch = getattr(server, "load_watch", None)     # a fake server of the tests may have none
        if watch is None:
            return
        try:
            await asyncio.to_thread(watch.finish, ok)
            from engine.llm.engines.load_profile import publish

            await publish(watch)
        except Exception as exc:
            logger.warning("Load of %s not measured: %s", server.model, exc)

    @staticmethod
    def _load_failed(server, exc: BaseException) -> None:
        """A start that failed (or was cancelled) before or after ready: its profile, published in the background."""
        watch = getattr(server, "load_watch", None)     # a fake server of the tests may have none
        if watch is None or watch.finished:
            return
        try:
            watch.finish(False, f"{type(exc).__name__}: {exc}")
            from engine.core.background_tasks import background
            from engine.llm.engines.load_profile import publish

            background.spawn(publish(watch), name="load-profile")
        except Exception as error:
            logger.warning("Load of %s not measured: %s", server.model, error)

    def kv_pool(self, features) -> KvPool:
        """The KV layout of the next start (kv_pool.py): unified only with llamacpp.kv_unified, >= 2 slots and the flag."""
        reserve = self.light_reserve() if callable(getattr(self, "light_reserve", None)) else 0
        return pool_for(self._settings, features, int(reserve or 0))

    def served_pool(self, model: str) -> KvPool | None:
        """The KV layout of the running server when it serves `model` (None: not running for it)."""
        server = self._server
        return getattr(server, "kv_pool", None) if server is not None and server.model == model else None

    async def _stop_server(self, keep: bool = False) -> None:
        """keep: a stop for another model or for idleness (engines.slot_across_swaps may keep its slot first)."""
        server, self._server = self._server, None
        self._ollama.gpu.remove_release_hook(self.release_gpu)
        if server:
            if keep and getattr(self, "slot_keeper", None) is not None:
                await self.slot_keeper.keep(server)
            began = time.monotonic()
            await server.stop()
            if getattr(self, "native_sleep", None) is not None:   # RT-8: a stop's cost, against a sleep's
                self.native_sleep.stopped(server.model, time.monotonic() - began)
            logger.info("llama-server for %s stopped", server.model)

    def _not_applicable(self, model: str) -> None:
        """The plan sent the model back to Ollama: not tried again for CRASH_WINDOW_S (handles() is False)."""
        self._cooldown_until[model] = max(self._cooldown_until.get(model, 0.0), time.time() + CRASH_WINDOW_S)

    def _throughput_failed(self, server, why) -> None:
        """RT-9: a failed start, an out-of-memory or a crash rolls adaptive slots and the option set back."""
        if getattr(self, "slot_planner", None) is not None and server is not None:
            self.slot_planner.failed(server, f"{type(why).__name__}: {why}" if isinstance(why, Exception) else why)
        if getattr(self, "param_tuner", None) is not None and server is not None:
            self.param_tuner.failed(server.model, str(why))

    def _record_crash(self, model: str) -> None:
        if (getattr(self, "slot_planner", None) is not None or getattr(self, "param_tuner", None) is not None) \
                and self._server is not None and self._server.model == model:
            self._throughput_failed(self._server, "the server crashed")
        now = time.time()
        self._crashes = [t for t in self._crashes if now - t < CRASH_WINDOW_S] + [now]
        if len(self._crashes) >= MAX_CRASHES:
            self._cooldown_until[model] = now + CRASH_WINDOW_S
            self._crashes.clear()
            logger.warning("llama-server failed %d times: %s goes back to Ollama for %d minutes",
                           MAX_CRASHES, model, CRASH_WINDOW_S // 60)

    def idle_limit(self, server=None) -> float:
        """Seconds of inactivity after which the server stops: llamacpp.idle_timeout_s, or with
        engines.adaptive_keep_alive the measured keep of its model (engine/llm/engines/keep_alive.py)."""
        configured = float(getattr(self._settings, "idle_timeout_s", 600) or 0)
        policy, server = getattr(self, "keep_alive_policy", None), server or self._server
        if policy is None or server is None or not configured:
            return configured
        size_mb = int(getattr(server, "vram_mb", 0) or 0) or None
        return policy.idle_s(server.model, configured, size_mb)

    async def _watch(self) -> None:
        """Stops the server when idle (like Ollama's keep_alive) and notices crashes while idle."""
        idle_limit = float(getattr(self._settings, "idle_timeout_s", 600) or 0)
        while self._server is not None:
            await asyncio.sleep(5)
            server = self._server
            if server is None:
                break
            await self.regrow_early(server)                # split by a start-up race: whole again (gpu_regrow.py)
            if (server := self._server) is None:
                break
            if getattr(self, "keep_alive_policy", None) is not None:      # engines.adaptive_keep_alive
                idle_limit = self.idle_limit(server)
            if not server.alive and not self._active:
                logger.warning("llama-server for %s exited: it will restart at the next request", server.model)
                async with self._lock:
                    if self._server is server:
                        self._record_crash(server.model)
                        await self._stop_server()
            elif self.idle_expired(idle_limit):        # never while a turn holds it (turn_context.py)
                if getattr(self, "native_sleep", None) is not None and await self.native_sleep.at_idle(self, server):
                    continue                           # RT-8: left asleep, no VRAM held (native_suspend.py)
                async with self._lock:
                    if self._server is server and not self._active:
                        await self._stop_server(keep=True)
