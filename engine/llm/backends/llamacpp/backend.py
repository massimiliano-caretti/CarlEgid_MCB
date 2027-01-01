"""The llama.cpp backend used by the model client (LlamaCppBackend) and its wiring."""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

import httpx


from engine.llm.backends.llamacpp.common import (BackendBusy, BackendInterrupted, BackendUnavailable,
                                                LocalModelUnavailable, logger)
from engine.llm.backends.llamacpp.server_args import (ServerFeatures)
from engine.llm.backends.llamacpp.openai_bridge import StreamMapper, _ollama_tool_calls, openai_payload
from engine.llm.backends.llamacpp import process as _process_module   # patched names: read at call time
from engine.llm.backends.llamacpp.calibration.mixin import CalibrationMixin
from engine.llm.backends.llamacpp.detection import DetectionMixin
from engine.llm.backends.llamacpp.gpu_regrow import GpuRegrowMixin
from engine.llm.backends.llamacpp.local_gpu import LocalGpuMixin
from engine.llm.backends.llamacpp.local_serving import LocalServingMixin
from engine.llm.backends.llamacpp.server_lifecycle import ServerLifecycleMixin
from engine.llm.backends.llamacpp.slot_state import SlotStateMixin
from engine.llm.backends.llamacpp.speculation_kind import SpeculationKindMixin
from engine.llm.backends.llamacpp.turn_context import TurnContextMixin
from engine.llm.backends.llamacpp.vram_yield import VramYieldMixin
from engine.core.service_views import ModelAccess
from engine.llm.speeds.inference_metrics import note_load

if TYPE_CHECKING:
    from engine.llm.backends.llamacpp.profile import ModelProfile

PROGRESS_TIMEOUT_S = 3.0             # GET /slots while a prompt is read (prefill_progress)
UNLOAD_WAIT_S = 5.0                  # an aborted request's release, before its server is stopped (unload)
UNLOAD_POLL_S = 0.1


class LlamaCppBackend(DetectionMixin, ServerLifecycleMixin, VramYieldMixin, TurnContextMixin, SlotStateMixin,
                      CalibrationMixin, LocalServingMixin, LocalGpuMixin, GpuRegrowMixin, SpeculationKindMixin):
    Unavailable = BackendUnavailable

    def __init__(self, settings, ollama, data_dir: Path, default_context: int = 16384,
                 release_before_generation: bool = True, gpu_probe: Callable | None = None,
                 which: Callable[[str], str | None] = shutil.which, agent_settings: Any = None):
        self._settings = settings
        self._ollama = ollama
        self._data_dir = Path(data_dir)
        self._store_file = self._data_dir / "llamacpp_models.json"
        self._default_context = default_context
        self._release_before_generation = release_before_generation
        self._gpu_probe, self._which = gpu_probe, which
        self._agent_settings = agent_settings           # agent.assist_off / size classes of the KV floor (precision.py)
        self._enabled: set[str] = set(getattr(settings, "models", None) or []) | self._load_store()
        self._profiles: dict[str, ModelProfile] = {}
        self._features: dict[str, ServerFeatures] = {}
        self._server: _process_module.LlamaServerProcess | None = None
        self._lock = asyncio.Lock()
        self._active = 0
        self._last_used = 0.0
        self._crashes: list[float] = []
        self._cooldown_until: dict[str, float] = {}
        self._incompatible: dict[str, str] = {}       # model -> why this llama-server cannot read it (until restart)
        self._warned: set[str] = set()
        self._watchdog: asyncio.Task | None = None
        self.last_fallback: dict[str, str] = {}
        self._yarn: dict[str, dict] = {}              # model -> {factor, native, context}: YaRN extension (planner)
        self._yarn_failed: dict[str, float] = {}      # model -> time until which YaRN is not offered again
        self._ollama_speculation: list[str] | None = None   # detected once (ollama serve --help)
        self._init_turn_context()                     # held and planned per turn (turn_context.py)
        self._init_local()                            # llamacpp.local_models: GGUFs without Ollama (local_serving.py)
        self._init_gpu_fit()                          # their GPU plan and what earlier starts taught (local_gpu.py)
        self._init_gpu_regrow()                       # a split server goes back whole (gpu_regrow.py)
        self._init_speculation()                      # the drafter rule's state (speculation_kind.py)
        # tokens of the light slot inside a unified KV pool (llamacpp.kv_unified; attach_llamacpp_backend sets it)
        self.light_reserve: Callable[[], int] | None = None
        # The engine selector (engine/llm/engines/turn_route.py) chose an engine for a turn's model: from then on the
        # opt-in also reads the turn's choice. False = only llamacpp.models (as before; the module is never imported)
        self.routed = False
        # engines.adaptive_keep_alive (engine/llm/engines/keep_alive.py, set by attach_llamacpp_backend): the idle stop
        # follows the measured returns of the model. None = llamacpp.idle_timeout_s (as before)
        self.keep_alive_policy = None
        # engines.slot_across_swaps (slot_keep.py, set by memory_reuse.attach): a model's slot kept across a swap or an
        # idle stop. None = only the same model's restart keeps it (slot_state.py, as before)
        self.slot_keeper = None
        # engines.small_model_coexistence (engine/llm/residency/coexistence.py, memory_reuse.attach): before a start the
        # small models placed beside the server leave the GPU. None = nothing (as before)
        self.small_models_give_way = None
        # engines.native_suspend (engine/llm/engines/native_suspend.py, memory_reuse.attach): llama-server sleeps by
        # itself at its idle limit and is left asleep when that is measured cheaper than a stop. None = as before
        self.native_sleep = None
        # RT-9 (engine/llm/engines/throughput.py, each None = as before): engines.llamacpp_router's RouterHost
        # (router_host.py), engines.adaptive_parallel's slot planner (engine/llm/engines/adaptive_slots.py),
        # engines.drafter_per_task's net-gain rule (engine/llm/speeds/drafter_net.py), engines.param_autocalibration's
        # last good options (engine/llm/engines/param_tuner.py)
        self.router = None
        self.slot_planner = None
        self.drafter_net = None
        self.param_tuner = None

    # ------------------------------------------------------------------ #
    # Opt-in per model
    # ------------------------------------------------------------------ #

    @property
    def enabled_models(self) -> set[str]:
        return set(self._enabled)

    def _load_store(self) -> set[str]:
        try:
            return set(json.loads(self._store_file.read_text(encoding="utf-8")).get("models") or [])
        except (OSError, ValueError):
            return set()

    async def set_enabled(self, model: str, enabled: bool) -> None:
        if enabled:
            self._enabled.add(model)
        else:
            self._enabled.discard(model)
            if self._server and self._server.model == model:
                async with self._lock:
                    await self._stop_server()
        self._data_dir.mkdir(parents=True, exist_ok=True)
        from engine.core.atomic_write import atomic_write

        atomic_write(self._store_file, json.dumps({"models": sorted(self._enabled)}, indent=1))
        self._update_dispatch()

    def _update_dispatch(self) -> None:
        self._ollama.dispatch = self if (self._enabled or self._yarn or self._aliases or self.routed) else None

    def route_turns(self) -> None:
        """The engine selector bound a turn's model to an engine (turn_route): the Ollama client asks this backend."""
        if not self.routed:
            self.routed = True
            self._update_dispatch()

    def opted_in(self, model: str) -> bool:
        """Switched on for llama.cpp (llamacpp.models, Settings > Models), unless the running turn chose another engine
        for it; or chosen for this turn although not switched on (the engine selector, turn_route.py)."""
        if self.routed:
            from engine.llm.engines.turn_route import current
            engine = current(model)
            if engine is not None:
                return engine == "llamacpp"
        return model in self._enabled

    def handles(self, model: str, messages: list[dict] | None = None) -> bool:
        """Cheap synchronous check: opted-in (or YaRN) model, no images (the vision projector stays on Ollama), no cooldown."""
        if model in self._yarn or model in self._aliases:
            return True                               # extended context / local model: Ollama could not serve it
        if not self.opted_in(model) or model in self._incompatible \
                or time.time() < self._cooldown_until.get(model, 0):
            return False
        return not any(m.get("images") for m in messages or [])

    # ------------------------------------------------------------------ #
    # YaRN context extension (decided by the memory planner)
    # ------------------------------------------------------------------ #

    async def release_gpu(self) -> None:
        """Called with the GPU taken exclusively (ComfyUI generation): the server frees its VRAM."""
        if self._release_before_generation and self._server is not None:
            async with self._lock:
                await self._stop_server()

    # ------------------------------------------------------------------ #
    # The chat bar's Model switch (engine/llm/residency/ollama_power.py)
    # ------------------------------------------------------------------ #

    async def load_for_switch(self, model: str) -> bool:
        """ON: starts the server of `model` (a local model or one opted in) as its first request would, without sending
        one; its idle timer starts. False when this backend does not serve it; a failure raises (the switch says it)."""
        if not self.handles(model):
            return False
        await self._acquire(model, None)
        self._release()
        return True

    async def stop_for_switch(self) -> str | None:
        """OFF: the server is stopped and its memory freed, never under a running request of its own. The stopped
        model, or None (nothing running, or a request in progress)."""
        async with self._lock:
            server = self._server
            if server is None or self._active:
                return None
            await self._stop_server()
        return server.model

    async def unload(self, model: str) -> bool:
        """
        The server of `model` stopped and its VRAM freed (OllamaClient.unload_model: a stalled model before the retry
        on a lighter one, engine/agents/loop/model_stall.py), never under a running request. True when stopped.
        `model` may be an alias of a local model (inkling-2-mini-base is served as inkling-2-mini): measured 2026-12-19,
        the comparison with the alias kept the stalled server and its 6.1 GB of VRAM, and the fallback ran 77% on the
        CPU. A request just aborted (the stall guard) is given UNLOAD_WAIT_S to release the server. A start frees
        Ollama's copy of its own model (OllamaClient.unload_model asks this backend first): the server is not there yet
        and the start holds the lock, so waiting for it would never end (found 2026-12-28).
        """
        if getattr(self, "_start_task", None) is not None and self._start_task is asyncio.current_task():
            return False
        served = self.served_name(model)
        for _ in range(int(UNLOAD_WAIT_S / UNLOAD_POLL_S)):
            if not self._active:
                break
            await asyncio.sleep(UNLOAD_POLL_S)
        async with self._lock:
            server = self._server
            if server is None or self._active or server.model not in (model, served):
                return False
            await self._stop_server()
        logger.info("llama-server of %s stopped: its GPU memory is free", served)
        return True

    async def prefill_progress(self, model: str) -> int | None:
        """
        Prompt tokens the running server has read so far for the request of `model` in progress (GET /slots: the busy
        slot's n_prompt_tokens_processed, else n_past), None when unknown: no server of that model, no busy slot, a
        build without the field, or no answer within PROGRESS_TIMEOUT_S. The stall guard tells a slow but
        progressing prefill from a stalled one with it (engine/agents/loop/model_stall.py).
        """
        server = self._server
        if server is None or not getattr(server, "alive", True) or server.model not in (model, self.served_name(model)):
            return None
        from engine.core.platform.http_client import make_client
        try:
            async with make_client("local", timeout=PROGRESS_TIMEOUT_S) as client:
                response = await client.get(f"{server.base_url}/slots")
            slots = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError) as exc:
            logger.debug("llama-server progress not read: %s", exc)
            return None
        return read_tokens(slots)

    async def shutdown(self) -> None:
        if self._watchdog:
            self._watchdog.cancel()
        async with self._lock:
            await self._stop_server()

    # ------------------------------------------------------------------ #
    # Chat (Ollama-compatible subset)
    # ------------------------------------------------------------------ #

    def _fallback(self, model: str, reason: str, *, transient: bool = False) -> Exception:
        self.last_fallback[model] = reason
        if self.routed:                               # a turn that chose llama.cpp is told why Ollama answers
            from engine.llm.engines.turn_route import fell_back
            fell_back(model, reason)
        if self.local_model(model) is not None:       # Ollama does not have it: a clear error, no fallback
            logger.warning("Local model %s not served: %s", model, reason)
            return LocalModelUnavailable(f"{model} (llama-server): {reason}")
        yarn = self._yarn.get(model)
        if not transient:                             # a busy server is not a failure of the YaRN extension
            self._yarn_failed_now(model, reason)
        if reason not in self._warned:
            self._warned.add(reason)
            logger.warning("llama.cpp backend not used for %s, falling back to Ollama: %s", model, reason)
        error = BackendUnavailable(reason)
        if yarn:                                      # Ollama serves the model at its native context only
            error.max_context = int(yarn["native"])
        return error

    def _client(self) -> httpx.AsyncClient:
        timeout = httpx.Timeout(float(getattr(self._settings, "request_timeout_s", 900) or 900), connect=10)
        return httpx.AsyncClient(timeout=timeout)

    async def chat_stream(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                          think: bool | None = None, options: dict | None = None, *,
                          format: dict | str | None = None) -> AsyncIterator[dict[str, Any]]:
        """
        Same chunks as OllamaClient.chat_stream. BackendUnavailable before the first chunk = use Ollama. A server that
        ran out of GPU memory before the first chunk is started again with fewer layers and the request sent once more
        (local_gpu.py), and so is one whose process died before it (_request_crashed): the caller sees one answer. A
        server dropped in the middle of the answer is BackendInterrupted: the agent loop asks the step once more, and
        the dead server is started again by that request (_ensure_server).
        """
        if not messages:                              # Ollama's "load only" request (warm-up): the server starts
            yield {"model": model, "message": await self._load_only(model, options), "done": True,
                   "done_reason": "load"}
            return
        yielded, served = False, self.served_name(model)
        async with self._ollama.gpu.shared():
            for last_try in (False, True):
                base_url = await self._acquire(model, options, self._need(served, messages, tools, think, options))
                payload = openai_payload(model, messages, tools, think, options, stream=True, format=format,
                                         single_system=True, images=self._reads_images(messages))
                if getattr(self._server, "route_name", None):     # RT-9: the router sends it to the model's server
                    payload["model"] = self._server.route_name
                ticket = self._calibration_window()           # P3-17: this request's speed, if calibrating
                try:
                    async with self._client() as client:
                        for attempt in range(2):                   # again once when the adapter field was refused
                            async with self.adapter_scope(model, base_url) as fields, client.stream(
                                    "POST", f"{base_url}/v1/chat/completions", json={**payload, **fields}) as response:
                                if response.status_code != 200:
                                    body = (await response.aread()).decode(errors="replace")
                                    if not attempt and self.lora_refused(model, response.status_code, body):
                                        continue
                                    raise self._fallback(model, f"llama-server {response.status_code}: {body[:300]}")
                                mapper = StreamMapper(model)
                                async for line in response.aiter_lines():
                                    if not line.startswith("data:"):
                                        continue
                                    data = line[5:].strip()
                                    if data == "[DONE]":
                                        break
                                    for chunk in mapper.feed(json.loads(data)):
                                        yielded = True
                                        yield chunk
                                self._calibration_observe(ticket, mapper.timings)
                                await self._speculation_observe(served, mapper.timings)   # INF-6
                                await self._confirm_gpu_fit()       # once per server: the VRAM left, measured
                                yielded = True                  # + the drafter (the live metrics' per-drafter rows)
                                yield {**mapper.final(), "speculation": getattr(self._server, "speculation", None)}
                                break
                    return
                except (BackendUnavailable, LocalModelUnavailable):
                    raise
                except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                    out_of_memory = await self._request_oom(served)
                    if not yielded and not last_try and (out_of_memory or await self._request_crashed(served)):
                        continue                    # a new server (fewer layers after an OOM), the same request
                    if not yielded:
                        raise self._fallback(model, f"{type(exc).__name__}: {exc}") from exc
                    raise BackendInterrupted(model, f"llama-server error during the answer: {exc}") from exc
                finally:
                    self._release()

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   think: bool | None = None, options: dict | None = None, *,
                   format: dict | str | None = None) -> dict[str, Any]:
        """Same result as OllamaClient.chat (the `message` field); sent once more after an out-of-memory server."""
        if not messages:                              # Ollama's "load only" request (warm-up): the server starts
            return await self._load_only(model, options)
        served = self.served_name(model)
        async with self._ollama.gpu.shared():
            for last_try in (False, True):
                base_url = await self._acquire(model, options, self._need(served, messages, tools, think, options))
                payload = openai_payload(model, messages, tools, think, options, stream=False, format=format,
                                         single_system=True, images=self._reads_images(messages))
                if getattr(self._server, "route_name", None):     # RT-9: the router sends it to the model's server
                    payload["model"] = self._server.route_name
                ticket = self._calibration_window()           # P3-17: this request's speed, if calibrating
                try:
                    async with self._client() as client:
                        for attempt in range(2):                   # again once when the adapter field was refused
                            async with self.adapter_scope(model, base_url) as fields:
                                response = await client.post(f"{base_url}/v1/chat/completions",
                                                             json={**payload, **fields})
                            if attempt or not self.lora_refused(model, response.status_code, response.text):
                                break
                    if response.status_code != 200:
                        raise self._fallback(model, f"llama-server {response.status_code}: {response.text[:300]}")
                    body = response.json()
                    choice = (body.get("choices") or [{}])[0].get("message") or {}
                    self._calibration_observe(ticket, body.get("timings"))
                    await self._speculation_observe(served, body.get("timings"))   # INF-6
                    await self._confirm_gpu_fit()
                    break
                except (BackendUnavailable, LocalModelUnavailable):
                    raise
                except (httpx.HTTPError, ValueError) as exc:
                    if not last_try and (await self._request_oom(served) or await self._request_crashed(served)):
                        continue
                    raise self._fallback(model, f"{type(exc).__name__}: {exc}") from exc
                finally:
                    self._release()
        message: dict[str, Any] = {"role": "assistant", "content": choice.get("content") or ""}
        if choice.get("reasoning_content"):
            message["thinking"] = choice["reasoning_content"]
        if choice.get("tool_calls"):
            message["tool_calls"] = _ollama_tool_calls(choice["tool_calls"])
        return message

    async def _load_only(self, model: str, options: dict | None) -> dict[str, Any]:
        """
        An empty request loads the model on Ollama (engine/app/warm_up.py). Here it starts the server at that context
        and sends nothing: a chat template refuses an empty conversation (Qwen3.5: "No messages provided"), and the
        fallback then loaded a second copy on Ollama, mostly in RAM, beside the server (measured 2026-11-30).
        """
        async with self._ollama.gpu.shared():
            await self._acquire(model, options)
            self._release()
        return {"role": "assistant", "content": ""}

    def _reads_images(self, messages: list[dict]) -> bool:
        """The running server loaded a projector and the request carries images (else they are left out, as before)."""
        return bool(getattr(self._server, "projector", False)) and any(m.get("images") for m in messages or [])

    async def _acquire(self, model: str, options: dict | None, need: int = 0) -> str:
        served = self.served_name(model)               # every alias of a local model: one server
        began, wall = time.perf_counter(), time.time()
        try:
            requested = int((options or {}).get("num_ctx") or 0)
            base_url = await (self._ensure_server(served, requested, need) if need else
                              self._ensure_server(served, requested))
        except BackendBusy as exc:
            raise self._fallback(model, str(exc), transient=True) from exc
        except BackendUnavailable as exc:
            raise self._fallback(model, str(exc)) from exc
        except Exception as exc:
            raise self._fallback(model, f"{type(exc).__name__}: {exc}") from exc
        if getattr(self._server, "started_at", 0) >= wall:    # this call started the server: its load time
            note_load(time.perf_counter() - began)
        if getattr(self, "native_sleep", None) is not None:   # RT-8: a sleeping server's wake timed
            self.native_sleep.note_request(self, self._server)
        self._active += 1
        self._last_used = time.time()
        self._turn_request(served)                     # inside a turn: the server is held and its context pinned
        if getattr(self, "keep_alive_policy", None) is not None:   # engines.adaptive_keep_alive: its returns
            self.keep_alive_policy.note_use("llama-server", served)
        self._note_temporary(self._server)
        if getattr(self, "slot_keeper", None) is not None:   # engines.slot_across_swaps: a temporary chat's slot
            self.slot_keeper.note_request(self._server)          # is never written
        return base_url

    def _release(self) -> None:
        self._active = max(0, self._active - 1)
        self._last_used = time.time()


def read_tokens(slots: Any) -> int | None:
    """The prompt tokens read by the busy slot of a GET /slots answer (None when no slot is busy or none tells it)."""
    for slot in slots if isinstance(slots, list) else []:
        if not isinstance(slot, dict) or not slot.get("is_processing"):
            continue
        for key in ("n_prompt_tokens_processed", "n_past"):
            if isinstance(slot.get(key), int):
                return int(slot[key])
    return None


def attach_llamacpp_backend(services: ModelAccess) -> LlamaCppBackend:
    """Creates the backend; the Ollama client routes to it only if at least one model is opted in."""
    settings = services.settings
    backend = LlamaCppBackend(
        settings.llamacpp, services.ollama, settings.paths.data_dir, default_context=settings.ollama.num_ctx,
        release_before_generation=settings.comfyui.free_llm_vram_before, agent_settings=settings.agent)
    if backend.enabled_models or backend.local_names:
        services.ollama.dispatch = backend
    if backend.local_names:                         # llamacpp.local_models: listed with Ollama's models
        services.models.extra_sources.append(backend.local_model_infos)
        services.models.refresh_hooks.append(backend.load_local_headers)
        services.ollama.local_show = backend.local_show
    from engine.llm.residency.backend_yield import install
    install(services)                               # a load on Ollama that needs the server's VRAM stops it first
    planner = getattr(services, "memory_planner", None)
    if planner is not None:
        planner.yarn_backend = backend              # YaRN extension of the context (agent.yarn: auto); turns forwarded
        backend.learned_growth = getattr(planner, "typical_growth", None)   # the turn's expected growth (pin)
    from engine.llm.residency.parallel_slot import pool_reserve
    backend.light_reserve = lambda: pool_reserve(settings)  # the light slot's share of a unified KV pool
    # RT-5 engines.load_profile (on): each start measured (engine/llm/engines/load_profile.py, imported at a start)
    backend.load_profile_on = lambda: bool(getattr(getattr(services.settings, "engines", None), "load_profile", True))
    # performance.chat_gpu_priority (on): a server split by a start-up race goes back whole on the GPU (gpu_regrow.py)
    backend.regrow_on = lambda: bool(getattr(getattr(services.settings, "performance", None), "chat_gpu_priority", True))
    return backend
