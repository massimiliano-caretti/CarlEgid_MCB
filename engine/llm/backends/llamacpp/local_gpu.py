"""
The GPU side of a dense local model's llama-server (a mixin of LlamaCppBackend, backend.py; the sizing is gpu_fit.py):

  _local_gpu_plan    the plan of a start (configured layers, else gpu_fit.plan from the free VRAM, the draft, the
                     adapters and what earlier starts taught), Ollama's GPU models released first (an embedding
                     model only, while another request runs) and the VRAM measured again after
  _ollama_makes_room an Ollama model that would be split only because ANOTHER program's model holds the GPU is left to
                     Ollama, which may put that model out (CarlEgid never does)
  _gpu_oom_retry     after an out-of-memory start: the plan of the one retry (fewer layers), remembered
  _request_oom       after a failed request: did the server run out of GPU memory? Recorded, the server stopped (it
                     is dead anyway) so the caller can send the request once more to a server with fewer layers
  _confirm_gpu_fit   after the first request a server served: the VRAM left is measured and remembered
  holds_gpu          CarlEgid's llama-server holds (or is taking) the GPU: the embedding model goes to the CPU
                     (performance.embedding_device auto, OllamaClient._embed_options)
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any

from engine.llm.backends.llamacpp import gpu_fit
from engine.llm.backends.llamacpp.common import MB, BackendUnavailable, GpuOutOfMemory, logger
from engine.llm.backends.llamacpp.gpu_fit_store import FILE_NAME, GpuFitStore, fit_key
from engine.llm.backends.llamacpp.local_models import DFLASH_FAMILY, MTP as MTP_TYPE, LocalModel, draft_args
from engine.llm.backends.llamacpp.speculation_kind import mode_of

SETTLE_POLLS, SETTLE_S = 20, 0.5          # after a failed server: wait (10 s at most) until its VRAM is released


@dataclass
class FitRun:
    """The GPU plan a server was started with, and what is needed to learn from it."""
    key: str
    plan: gpu_fit.GpuPlan
    cost_mb: float                        # one more layer's VRAM
    total_mb: int
    auto: bool                            # planned (n_gpu_layers auto): what it teaches is used by later starts


class LocalGpuMixin:
    def _init_gpu_fit(self) -> None:
        self._gpu_fit_store = GpuFitStore(self._data_dir / FILE_NAME)
        self._draft_profiles: dict[str, tuple[Any, Any]] = {}     # draft path -> (file key, profile or None)
        self._oom_layers: dict[str, int] = {}                     # local model -> -ngl of its next start (one retry)
        self._starting = False

    # --------------------------------------------------------------------------- #
    # Plan of a start
    # --------------------------------------------------------------------------- #

    def _fit_key(self, local: LocalModel, binary: str, context: int, drafted: bool = True) -> str:
        try:
            build = f"{binary}@{int(os.path.getmtime(binary))}"
        except OSError:
            build = str(binary)
        draft = (local.draft_path or local.draft_type) if drafted else ""      # the drafter rule left it out: none
        return fit_key(local.name, build, context, self._cache_type(local.name), draft,
                       len(local.adapters))         # an embedded MTP draft: its type (its own learned margin)

    async def _draft_profile(self, path: str) -> tuple[Any, int]:
        """(the draft file's header as a profile, None when not readable; its size), the header read once per file."""
        from engine.llm.backends.llamacpp.gguf_header import as_show
        from engine.llm.backends.llamacpp.profile import profile_from_show

        key = self._file_key(path)
        cached = self._draft_profiles.get(path)
        if cached is None or cached[0] != key:
            try:
                shown = await asyncio.to_thread(as_show, path, True)
                cached = (key, profile_from_show("draft", shown, key[1] if key else 0))
            except (OSError, ValueError) as exc:
                logger.debug("Header of the draft %s not read (%s): its file size is counted", path, exc)
                cached = (key, None)
            self._draft_profiles[path] = cached
        return cached[1], (key[1] if key else 0)

    async def _speculation_bytes(self, args: list[str], context: int) -> int:
        """The VRAM of the draft FILE a start's speculation args load (0: no file - an MTP head inside the model's own
        GGUF is in its layers, n-gram lookup holds nothing on the GPU)."""
        if "--model-draft" not in args[:-1]:
            return 0
        profile, size = await self._draft_profile(args[args.index("--model-draft") + 1])
        return gpu_fit.draft_gpu_bytes(profile, context, size, mode_of(args))

    async def _draft_bytes(self, local: LocalModel, context: int, features) -> int:
        """The VRAM of the model's own draft file when this build uses it (an MTP head inside the model's GGUF is
        already in the model's layers: its draft context is llama.cpp's --fit and the learned margin)."""
        return 0 if local.draft_embedded else await self._speculation_bytes(draft_args(local, features), context)

    def _projector_bytes(self, local: LocalModel, features) -> int:
        """The vision projector's VRAM when it is loaded on the GPU (vision_args)."""
        from engine.llm.backends.llamacpp.switches import vision_args

        args = vision_args(self._settings, local, features)
        return 0 if not args or "--no-mmproj-offload" in args else os.path.getsize(args[1])

    @staticmethod
    def _lora_bytes(local: LocalModel, features) -> int:
        """Every adapter local_args loads (all of them or none)."""
        paths = list(local.adapters.values())
        if not paths or not features.has("--lora") or not all(os.access(p, os.R_OK) for p in paths):
            return 0
        return sum(os.path.getsize(p) for p in paths)

    async def _local_gpu_plan(self, local: LocalModel, profile, context: int, gpu, features, binary: str,
                              speculation: list[str] | None = None) -> tuple[FitRun, list[str], int]:
        """(the plan, [], 0): the configured layers, a retry's, else planned after releasing Ollama's GPU models (the
        two empty values: nothing left for the caller to unload). speculation: the start's chosen speculation args
        (None = the model's own draft as configured; the drafter rule may have left it out)."""
        cache_type = self._cache_type(local.name)
        lora = self._lora_bytes(local, features)
        cost = gpu_fit.layer_cost_mb(profile, context, cache_type, lora)
        drafted = speculation is None or "--model-draft" in speculation or MTP_TYPE in speculation
        key = self._fit_key(local, binary, context, drafted)
        retry = self._oom_layers.pop(local.name, None)
        if retry is not None or local.n_gpu_layers is not None or not gpu.available:
            layers = retry if retry is not None else (local.n_gpu_layers or 0) if gpu.available else 0
            return FitRun(key, gpu_fit.GpuPlan(layers), cost, gpu.total_mb, local.n_gpu_layers is None), [], 0
        learned = self._gpu_fit_store.get(key)
        draft = await (self._draft_bytes(local, context, features) if speculation is None
                       else self._speculation_bytes(speculation, context))
        outside = draft if speculation is not None and mode_of(speculation) in DFLASH_FAMILY else 0
        needs = gpu_fit.GpuNeeds(draft, lora, int(learned.get("compute_mb") or 0) * MB,
                                 int(learned.get("extra_mb") or 0), self._projector_bytes(local, features), outside)
        capable = gpu_fit.fit_capable(features) and str(getattr(self._settings, "fit", "auto")).lower() != "off"

        def plan(free_mb: int) -> gpu_fit.GpuPlan:
            return gpu_fit.plan(profile, free_mb, gpu.total_mb, context, cache_type, self._reserve_mb(gpu.total_mb),
                                needs, capable)

        chosen = plan(gpu.free_mb)
        if chosen.layers <= profile.block_count:
            # Not whole: Ollama's GPU models are released BEFORE sizing and the plan made from the VRAM measured after
            # (measured: a 660 MB runner of Ollama beside a 27B planned with its size counted as free still ran out
            # of memory; what a runner really holds is more than Ollama reports). A local model has no fallback on
            # Ollama, so nothing is unloaded for a start that then does not happen
            names, others_mb = await self._reclaimable_ollama()
            await self._ollama_makes_room(local, plan, gpu.free_mb + others_mb, profile.block_count)
            if others_mb:
                await self._unload_ollama_models(names)
                gpu = await self._settled_gpu(gpu.free_mb + others_mb)
                chosen = plan(gpu.free_mb)
        logger.info("%s: %s (%d MB free, draft %d MB, adapters %d MB of %d, learned margin %d MB)", local.name,
                    f"llama.cpp --fit keeping {chosen.fit_target_mb} MB free (estimate {chosen.layers})" if chosen.fit
                    else f"{min(chosen.layers, profile.block_count)} of {profile.block_count} layers on the GPU",
                    gpu.free_mb, needs.draft_bytes // MB, chosen.lora_share_mb, lora // MB, needs.extra_mb)
        return FitRun(key, chosen, cost, gpu.total_mb, True), [], 0

    async def _ollama_makes_room(self, local: LocalModel, plan, free_mb: int, blocks: int) -> None:
        """
        Raises BackendUnavailable (Ollama answers, nothing unloaded, the verdict kept for the crash window so a turn
        does not change engine between two steps) when `local` is an Ollama model, still split with `free_mb`, and the
        GPU memory another program's Ollama model holds is what is missing. Split, a 9B wrote 1 token per second on a
        busy processor instead of 50 (measured 2026-12-28). A GGUF of llamacpp.local_models has no Ollama to go to.
        """
        if self.local_model(local.name) is not None or (short := plan(free_mb)).layers > blocks:
            return
        from engine.llm.engines.ollama_owners import classify

        try:
            running = await self._ollama.list_running()
        except Exception:                                 # Ollama does not answer: it could not serve it either
            return
        foreign = set(classify(self._ollama, running).foreign)
        held = [entry for entry in running if (entry.get("name") or entry.get("model")) in foreign]
        held_mb = sum(int(entry.get("size_vram") or 0) for entry in held) // MB
        if held_mb and plan(free_mb + held_mb).layers > short.layers:
            self._not_applicable(local.name)
            names = ", ".join(sorted(foreign))
            raise BackendUnavailable(f"another program's model ({names}) holds {held_mb} MB of the GPU: Ollama can "
                                     "make room for this one")

    async def _reclaimable_ollama(self) -> tuple[list[str], int]:
        """CarlEgid's own Ollama models on the GPU a start may unload (never another program's: detection.
        _own_ollama_on_gpu): every one, or only embedding models while another request runs (a chat in the middle of
        a turn keeps its model)."""
        from engine.llm.backends.embed_guard import _is_embedding_name

        running = await self._own_ollama_on_gpu()
        busy = int(getattr(self._ollama.gpu, "requests_in_progress", 0) or 0) > 1     # ours + another one
        chosen = [entry for entry in running
                  if not busy or _is_embedding_name(str(entry.get("name") or entry.get("model") or ""))]
        return ([str(entry.get("name") or entry.get("model")) for entry in chosen],
                sum(int(entry.get("size_vram") or 0) for entry in chosen) // MB)

    # --------------------------------------------------------------------------- #
    # Out of memory: remembered, one retry with fewer layers
    # --------------------------------------------------------------------------- #

    def _remember_oom(self, run: FitRun, model: str, layers: int | None, failed_mb: int) -> int:
        """The failure is remembered; the -ngl of the next start (fewer layers)."""
        planned = layers if layers is not None else run.plan.layers
        learned = self._gpu_fit_store.get(run.key)
        fewer = gpu_fit.retry_layers(planned, failed_mb, run.cost_mb, learned.get("worked_layers"))
        if run.auto:
            self._gpu_fit_store.failed(run.key, planned, int((planned - fewer) * run.cost_mb), run.total_mb)
        self._oom_layers[model] = fewer
        logger.warning("llama-server of %s ran out of GPU memory with %d layers on the GPU (failed allocation %d MB): "
                       "the next start uses %d", model, planned, failed_mb, fewer)
        return fewer

    async def _gpu_oom_retry(self, local: LocalModel | None, run: FitRun | None, error: GpuOutOfMemory,
                             server, free_before_mb: int):
        """The plan of the one retry after an out-of-memory start (None = nothing fewer to try)."""
        if local is None or run is None:
            return None
        printed = (await asyncio.to_thread(server.memory)).layers if run.plan.fit and server is not None else None
        layers = printed if printed is not None else run.plan.layers
        if layers <= 0:                                   # nothing fewer than the CPU only
            return None
        self._remember_oom(run, local.name, layers, error.failed_mb)
        await self._settled_gpu(free_before_mb)
        retry = self._oom_layers.pop(local.name)
        return FitRun(run.key, gpu_fit.GpuPlan(retry), run.cost_mb, run.total_mb, run.auto)

    async def _settled_gpu(self, free_before_mb: int):
        """The GPU once a stopped server's VRAM is back (a crashing one may still be printing its backtrace)."""
        gpu = await self._gpu()
        for _ in range(SETTLE_POLLS):
            if not gpu.available or gpu.free_mb >= free_before_mb - gpu_fit.SAFETY_MB:
                break
            await asyncio.sleep(SETTLE_S)
            gpu = await self._gpu()
        return gpu

    async def _request_oom(self, model: str) -> bool:
        """A request to the server of `model` failed: True when it ran out of GPU memory (remembered, stopped)."""
        server = self._server
        run = getattr(server, "gpu_fit", None)
        if server is None or run is None or server.model != model:
            return False
        memory = await asyncio.to_thread(server.memory, True)
        if not memory.oom:
            return False
        started = await asyncio.to_thread(server.memory)
        self._remember_oom(run, model, started.layers if run.plan.fit else run.plan.layers, memory.failed_mb)
        self._throughput_failed(server, "out of GPU memory during a request")   # RT-9 (no-op with its switches off)
        async with self._lock:
            if self._server is server:
                await self._stop_server()
        await self._settled_gpu(getattr(server, "free_before_mb", 0))
        return True

    # --------------------------------------------------------------------------- #
    # A first request served: what was left, measured
    # --------------------------------------------------------------------------- #

    async def _confirm_gpu_fit(self) -> None:
        """Once per server: the VRAM left after its first request, the layers and compute llama.cpp printed."""
        server = self._server
        run = getattr(server, "gpu_fit", None)
        if run is None or server.fit_confirmed or not run.auto:
            return
        server.fit_confirmed = True
        try:
            gpu = await self._gpu()
            if not gpu.available:
                return
            started = await asyncio.to_thread(server.memory)
            layers = started.layers if run.plan.fit else run.plan.layers
            state = self._gpu_fit_store.worked(run.key, layers, gpu.free_mb, run.cost_mb, run.total_mb,
                                               started.compute_mb)
            logger.info("%s served its first request with %s layers on the GPU: %d MB of VRAM left (learned margin "
                        "%d MB)", server.model, "?" if layers is None else layers, gpu.free_mb,
                        int(state.get("extra_mb") or 0))
        except Exception as exc:                          # a measurement: never the request's failure
            logger.debug("VRAM after the first request not measured: %s", exc)

    def holds_gpu(self) -> bool:
        """CarlEgid's llama-server holds the GPU, or is starting on it (a CPU-only local server does not)."""
        server = self._server
        if self._starting:
            return True
        return server is not None and server.alive and getattr(server, "gpu_layers", None) != 0
