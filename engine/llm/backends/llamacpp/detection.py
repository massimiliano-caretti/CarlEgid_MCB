"""
What the llama.cpp backend can do with a model on this machine (a mixin of LlamaCppBackend, backend.py): the
server's features, speculative decoding, YaRN, the model's profile, the GPU and Ollama's share of it, the context
and cache type to start with, and the status shown to the user.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING


from engine.core.i18n import msg

from engine.llm.backends.llamacpp.common import (DOCS_URL, MB,
                                                logger)
from engine.llm.backends.llamacpp.server_args import (ServerFeatures, ollama_speculation_options, parse_help, speculation_args)
from engine.llm.backends.llamacpp.process import (
    CRASH_WINDOW_S,
    Detection,
    _mtime,
    _program_output,
    find_binary,
)
from engine.llm.backends.llamacpp.gpu_split import split_reserve_mb
from engine.llm.backends.llamacpp.profile import (auto_reserve_mb, gguf_path_from_show, op_offload_args, plan_cpu_moe,
                                                 profile_from_show)
from engine.llm.residency.precision import llamacpp_cache_type

HARDWARE_CACHE_S = 300.0                         # the builds found are read again after this (or by Settings > Models)

if TYPE_CHECKING:
    from engine.llm.backends.llamacpp.profile import ModelProfile


class DetectionMixin:
    def yarn_available(self, model: str) -> bool:
        """A llama-server exists and YaRN did not fail recently for this model."""
        return bool(self.binary()) and time.time() >= self._yarn_failed.get(model, 0)

    def set_yarn(self, model: str, factor: int, native: int, context: int) -> None:
        self._yarn[model] = {"factor": int(factor), "native": int(native), "context": int(context)}
        self._update_dispatch()

    def clear_yarn(self, model: str) -> None:
        if self._yarn.pop(model, None) is not None:
            self._update_dispatch()

    def yarn_plan(self, model: str) -> dict | None:
        plan = self._yarn.get(model)
        return dict(plan) if plan else None

    def _yarn_failed_now(self, model: str, reason: str) -> None:
        """The extended model cannot be served: the planner decides again without YaRN (not offered for a while)."""
        if model in self._yarn:
            self._yarn_failed[model] = time.time() + CRASH_WINDOW_S
            self.clear_yarn(model)
            logger.warning("YaRN extension of %s dropped (%s): back to its native context on Ollama", model, reason)

    # ------------------------------------------------------------------ #
    # Detection
    # ------------------------------------------------------------------ #

    def binary(self) -> str | None:
        """llamacpp.binary when set (as before), else the present build that suits this computer's accelerator."""
        configured = getattr(self._settings, "binary", "") or ""
        if configured:
            return find_binary(configured, self._which)
        choice = self.hardware().choice
        return choice.build.path if choice.build else None

    def hardware(self, refresh: bool = False):
        """The accelerator and the matching build (hardware.py), cached for HARDWARE_CACHE_S; refresh = read again."""
        cached = getattr(self, "_hardware_cache", None)
        if cached is not None and not refresh and time.monotonic() - cached[0] < HARDWARE_CACHE_S:
            return cached[1]
        from engine.llm.backends.llamacpp import process as process_module
        from engine.llm.backends.llamacpp.hardware import hardware
        configured = getattr(self._settings, "binary", "") or ""
        found = hardware(self._settings, self._which, tuple(process_module.CONVENTIONAL_BINARIES),
                         find_binary(configured, self._which) if configured else None)
        self._hardware_cache = (time.monotonic(), found)
        return found

    async def features(self, binary: str) -> ServerFeatures:
        key = f"{binary}:{_mtime(binary)}"
        if key not in self._features:
            try:
                output = await _program_output([binary, "--help"], 30)
                self._features[key] = parse_help(output.decode(errors="replace"))
            except (OSError, asyncio.TimeoutError) as exc:
                logger.warning("Could not read the options of %s: %s", binary, exc)
                self._features[key] = ServerFeatures()
        return self._features[key]

    async def _draft_path(self) -> str | None:
        """The configured draft model: a readable GGUF path, or an Ollama model whose GGUF is readable."""
        configured = str(getattr(self._settings, "draft_model", "") or "").strip()
        if not configured:
            return None
        expanded = os.path.expanduser(configured)
        if os.path.isabs(expanded):
            return expanded if os.path.isfile(expanded) and os.access(expanded, os.R_OK) else None
        try:
            profile = await self.profile(configured)
        except Exception as exc:
            logger.warning("Draft model %s not usable: %s", configured, exc)
            return None
        path = profile.gguf_path
        return path if path and os.path.isfile(path) and os.access(path, os.R_OK) else None

    async def speculation(self, features: ServerFeatures) -> list[str]:
        """Speculative decoding flags for the next server start (llamacpp.speculative: auto | off)."""
        mode = str(getattr(self._settings, "speculative", "auto") or "auto")
        if mode.lower() in ("off", "false", "0", "no"):
            return []
        draft = await self._draft_path()
        if getattr(self._settings, "draft_model", "") and draft is None:
            logger.warning("llamacpp.draft_model %r is not a readable GGUF: n-gram speculation instead (if supported)",
                           getattr(self._settings, "draft_model", ""))
        return speculation_args(features, mode, draft, int(getattr(self._settings, "draft_max", 0) or 0))

    async def ollama_speculation(self) -> list[str]:
        """Speculative-decoding settings of the installed Ollama (detected from `ollama serve --help`, once)."""
        if self._ollama_speculation is None:
            found: list[str] = []
            binary = self._which("ollama")
            if binary:
                try:
                    output = await _program_output([binary, "serve", "--help"], 10)
                    found = ollama_speculation_options(output.decode(errors="replace"))
                except (OSError, asyncio.TimeoutError) as exc:
                    logger.debug("ollama serve --help not readable: %s", exc)
            self._ollama_speculation = found
        return self._ollama_speculation

    async def profile(self, model: str) -> ModelProfile:
        if model not in self._profiles:
            local = self.local_model(model)              # a local GGUF: its own header (local_serving.py)
            shown = await (self._local_shown(local) if local is not None else self._ollama.show_model(model))
            path = local.gguf if local is not None else gguf_path_from_show(shown)
            size = os.path.getsize(path) if path and os.path.isfile(path) else 0
            self._profiles[model] = profile_from_show(model, shown, size)
        return self._profiles[model]

    async def _gpu(self):
        if self._gpu_probe is None:
            from engine.llm.residency.memory_planner import query_gpu_memory

            async def probe():                    # nvidia-smi, else an AMD / Apple GPU's memory (accelerators.py)
                found = await query_gpu_memory()
                if found.available:
                    return found
                from engine.llm.backends.llamacpp.accelerators import accelerator_memory
                return await asyncio.to_thread(accelerator_memory, self.hardware().accelerators)
            self._gpu_probe = probe
        return await self._gpu_probe()

    async def _ollama_vram_mb(self, model: str | None = None) -> int:
        """VRAM held by Ollama for the model (all models if None): it is freed before the server starts."""
        try:
            running = await self._ollama.list_running()
        except Exception:
            return 0
        return sum((r.get("size_vram") or 0) for r in running
                   if model is None or (r.get("name") or r.get("model")) == model) // MB

    async def _own_ollama_on_gpu(self) -> list[dict]:
        """Ollama's models on the GPU that are CarlEgid's own (engine/llm/engines/ollama_owners.py): the only ones a
        start may unload or count as free. Ollama is shared: another program's model is never unloaded (RT-1)."""
        from engine.llm.engines.ollama_owners import classify

        try:
            running = await self._ollama.list_running()
        except Exception:
            return []
        own = set(classify(self._ollama, running).own)
        return [entry for entry in running
                if entry.get("size_vram") and (entry.get("name") or entry.get("model")) in own]

    async def _own_ollama_vram_mb(self, model: str | None = None) -> int:
        """_ollama_vram_mb of CarlEgid's own models only (another program's VRAM is never counted as reclaimable)."""
        return sum(int(entry.get("size_vram") or 0) for entry in await self._own_ollama_on_gpu()
                   if model is None or (entry.get("name") or entry.get("model")) == model) // MB

    async def _unload_ollama_models(self, names: list[str] | None = None) -> None:
        """Unloads CarlEgid's own models Ollama keeps on the GPU (`names`, None = every one of them; another
        program's never) and waits (10 s at most) until their VRAM is released."""
        chosen = [entry.get("name") or entry.get("model") for entry in await self._own_ollama_on_gpu()
                  if names is None or (entry.get("name") or entry.get("model")) in names]
        for name in chosen:
            await self._ollama.unload_model(name)
        for _ in range(20):
            if not sum([await self._ollama_vram_mb(name) for name in chosen]):
                return
            await asyncio.sleep(0.5)

    def _reserve_mb(self, total_mb: int) -> int:
        configured = int(getattr(self._settings, "vram_reserve_mb", 0) or 0)
        return configured if configured > 0 else auto_reserve_mb(total_mb) + split_reserve_mb(self._nvidia_count())

    def _nvidia_count(self) -> int:
        """The NVIDIA cards of this computer (the cached hardware: no probe); 1 when it cannot be read."""
        try:
            found = next((a for a in self.hardware().accelerators if a.vendor == "nvidia"), None)
        except Exception:
            return 1
        return int(getattr(found, "count", 1) or 1) if found is not None else 1

    async def gpu_cards(self, accelerators=None) -> list:
        """Every card with its memory (gpu_cards.py): nvidia-smi's, asked only on a computer with an NVIDIA card,
        and the AMD, Intel and Apple ones (sysfs, in a worker thread)."""
        from engine.llm.backends.llamacpp.gpu_cards import nvidia_cards, nvidia_text, other_cards
        from engine.llm.backends.llamacpp.host_probe import HostProbe

        accelerators = self.hardware().accelerators if accelerators is None else accelerators
        probe = HostProbe(self._which)
        cards = nvidia_cards(await nvidia_text(), probe) if any(a.vendor == "nvidia" for a in accelerators) else []
        return cards + await asyncio.to_thread(other_cards, accelerators, probe)

    async def hardware_view(self, refresh: bool = False) -> dict:
        """hardware().to_dict() with every card and the split over several GPUs (Settings > Models, the guide)."""
        from engine.llm.backends.llamacpp.gpu_split import split_plan

        found = await asyncio.to_thread(self.hardware, refresh)
        cards = await self.gpu_cards(found.accelerators)
        return {**found.to_dict(), "cards": [card.to_dict() for card in cards], "split": split_plan(cards)}

    async def _split(self, features: ServerFeatures, fitted: bool) -> tuple[list[str], dict | None]:
        """(the arguments, the environment) that spread one server over several NVIDIA cards (gpu_split.py); ([], None)
        with one card (no probe then: the command line of before) or when llama.cpp's --fit places the layers."""
        if fitted or self._nvidia_count() < 2:
            return [], None
        from engine.llm.backends.llamacpp.gpu_split import SPLIT_ENV, split_args, split_plan

        args = split_args(split_plan(await self.gpu_cards()), features)
        return args, (dict(SPLIT_ENV) if args else None)

    def _context_for(self, profile: ModelProfile, requested: int = 0) -> int:
        configured = self._configured_context(profile.name)   # a local model's own context, else llamacpp.context
        context = max(requested or 0, configured or self._default_context)
        yarn = self._yarn.get(profile.name)
        if yarn:                                      # extended: up to native x factor (what the planner decided)
            return min(max(requested or 0, yarn["context"]), yarn["native"] * yarn["factor"])
        return min(context, profile.context_length) if profile.context_length else context

    async def detect(self, model: str, requested_context: int = 0) -> Detection:
        binary = self.binary()
        if not binary:
            return Detection(model, "missing_binary", msg(
                "llama-server was not found on the PATH or at llamacpp.binary. Install llama.cpp yourself (see {url}) "
                "and set its path in config/settings.yaml.", url=DOCS_URL))
        try:
            profile = await self.profile(model)
        except Exception as exc:
            return Detection(model, "error", msg("Could not read the model from Ollama: {error}", error=exc))
        result = Detection(model, "not_applicable", "", is_moe=profile.is_moe, size_mb=profile.file_bytes // MB,
                           block_count=profile.block_count, gguf_path=profile.gguf_path)
        if not profile.is_moe:
            if model in self._enabled:                # served as a local model (server_lifecycle._dense_opt_in)
                result.status = "available"
                result.reason = msg("Dense model switched on: llama-server serves it from Ollama's own file, "
                                    "faster than Ollama here. Without a GPU it goes back to Ollama.")
            else:
                result.reason = msg("Not a Mixture-of-Experts model: Ollama already handles it well.")
            return result
        if not profile.gguf_path or not os.path.isfile(profile.gguf_path) or not os.access(profile.gguf_path, os.R_OK):
            result.reason = msg("The GGUF file of the model in Ollama's store is not readable: {path}",
                                path=profile.gguf_path or "?")
            return result
        gpu = await self._gpu()
        if not gpu.available:
            result.reason = msg("No supported GPU detected: llama.cpp would bring no advantage.")
            return result
        held = self._server.model == model if self._server else False
        available = gpu.free_mb + await self._ollama_vram_mb()          # start-up frees every Ollama model if needed
        result.available_vram_mb = available
        context = self._context_for(profile, requested_context)
        cpu_layers = self._manual_cpu_moe(profile)
        if cpu_layers is None:
            cpu_layers = plan_cpu_moe(profile, available, context, self._cache_type(model), self._reserve_mb(gpu.total_mb))
        result.cpu_moe_layers = cpu_layers
        if held:
            result.status, result.cpu_moe_layers = "available", self._server.cpu_moe_layers
            result.reason = msg("Running: experts of {layers} layers in RAM, attention and KV cache on the GPU.",
                                layers=self._server.cpu_moe_layers)
        elif cpu_layers is None:
            result.reason = msg("Even attention and KV cache do not fit in the free VRAM ({vram} MB).", vram=available)
        elif cpu_layers == 0:
            result.reason = msg("The model fits in the VRAM: Ollama is already optimal.")
        else:
            result.status = "available"
            result.reason = msg("Available: experts of {layers} of {total} layers in RAM, the rest on the GPU.",
                                layers=cpu_layers, total=profile.block_count)
        return result

    def _cache_type(self, model: str = "") -> str:     # raised to q8_0 for a small model (engine/llm/residency/precision.py)
        tuner = getattr(self, "param_tuner", None)       # RT-9 engines.param_autocalibration: the set's KV type
        if tuner is not None and (tuned := tuner.cache_type(model)):
            return tuned
        return llamacpp_cache_type(str(getattr(self._settings, "cache_type", "q8_0") or "f16"), model, self._agent_settings)

    def _op_offload_args(self, features: ServerFeatures, profile: ModelProfile, cpu_layers: int, available_mb: int,
                         context: int, model: str, total_mb: int) -> list[str]:
        """--no-op-offload when llamacpp.op_offload asks for it or (auto) its copies would not fit (profile.py)."""
        return op_offload_args(getattr(self._settings, "op_offload", "auto"), features, profile, cpu_layers,
                               available_mb, context, self._cache_type(model), self._reserve_mb(total_mb))

    def _manual_cpu_moe(self, profile: ModelProfile) -> int | None:
        value = getattr(self._settings, "n_cpu_moe", "auto")
        if isinstance(value, int) or str(value).isdigit():
            return min(int(value), profile.block_count or int(value))
        return None

    async def status(self, models: list[str]) -> dict:
        view = await self.hardware_view(True)                     # Settings > Models: read the builds again
        binary = self.binary()
        details = []
        for name in models:
            detection = await self.detect(name)
            details.append({**detection.to_dict(), "enabled": name in self._enabled,
                            "running": bool(self._server and self._server.alive and self._server.model == name),
                            "last_fallback": self.last_fallback.get(name)})
        speculation: dict = {"mode": str(getattr(self._settings, "speculative", "auto") or "auto"), "server": []}
        features = None
        if binary:
            try:
                features = await self.features(binary)
                speculation["server"] = await self.speculation(features)
            except Exception as exc:
                logger.debug("Speculation flags not computed: %s", exc)
        # Ollama: reported only (its server is not started by CarlEgid; no request option exists for it)
        speculation["ollama"] = await self.ollama_speculation()
        if self._per_turn_on():                        # INF-6: per turn kind, the running server's mode
            speculation.update(self.speculation_state())
        drafters = self.drafter_status(features)       # the drafter rule: each model's drafter, measured per kind
        local = self.local_status()                    # llamacpp.local_models and their aliases
        for entry in local:
            entry["drafter"] = drafters["models"].get(entry["name"])
        return {"binary": binary, "docs_url": DOCS_URL, "models": details, "speculation": speculation,
                "local_models": local, "drafters": drafters,
                "hardware": view}                         # the accelerator, every card, the builds, the one in use

    # ------------------------------------------------------------------ #
    # Server supervision
    # ------------------------------------------------------------------ #
