"""SteeringBackend: the worker lifecycle and the GPU plan, the Ollama-compatible chat, and its registration."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import httpx

from engine.core.i18n import msg
from engine.llm.activation_steering.chat_format import OutputSplitter, to_template_messages
from engine.llm.activation_steering.model_files import ModelFolder

from engine.llm.activation_steering.backend.lab import LabMixin
from engine.llm.activation_steering.backend.models import (
    DURATIONS, PROJECT_ROOT, SteeredModel, SteeringError, logger, _NeverRaised, _chunk, _error_text, _stop_quietly,
)
from engine.llm.activation_steering.backend.registry import RegistryMixin
from engine.llm.activation_steering.backend.worker_process import WorkerProcess, find_worker_python
from engine.core.service_views import ModelAccess
from engine.core.platform import spawn


# ---------------------------------------------------------------------------
# Backend
# ---------------------------------------------------------------------------

class SteeringBackend(RegistryMixin, LabMixin):
    Unavailable = _NeverRaised

    def __init__(self, settings, ollama, data_dir: Path, gpu_probe: Callable | None = None,
                 release_before_generation: bool = True, parse_tool_calls: Callable | None = None):
        self._settings, self._parse_tool_calls = settings, parse_tool_calls   # tool_call_repair's reader (None: kept)
        self._ollama = ollama
        self._data_dir = Path(data_dir)
        self._store_file = self._data_dir / "steering_models.json"
        self._gpu_probe = gpu_probe
        self._release_before_generation = release_before_generation
        self._models: dict[str, SteeredModel] = {}
        self._aliases: dict[str, str] = {}                    # old "<name>:steered" of a plain model -> its name
        self._folders: dict[str, ModelFolder | str] = {}      # path -> folder info or error text
        self._live: dict[str, dict[str, float]] = {}          # model -> live scales set with the slider
        self._worker: WorkerProcess | None = None
        self._worker_model: str | None = None
        self._lock = asyncio.Lock()
        self._generation_lock = asyncio.Lock()                # one answer at a time per worker
        self._active = 0
        self._last_used = 0.0
        self._watchdog: asyncio.Task | None = None
        self._probe_cache: dict[str, dict] = {}
        self._reload_models()

    # ------------------------------------------------------------------ #
    # Environment and worker lifecycle
    # ------------------------------------------------------------------ #

    def worker_python(self) -> str | None:
        return find_worker_python(getattr(self._settings, "python", "") or "")

    async def probe(self, refresh: bool = False) -> dict:
        """Packages of the worker environment (torch, transformers, bitsandbytes...), without loading a model."""
        python = self.worker_python()
        if not python:
            return {"python": None, "ok": False, "error": msg(
                "No Python environment with torch and transformers was found: set steering.python in config/settings.yaml")}
        if refresh or python not in self._probe_cache:
            try:
                process = await spawn.start(
                    python, "-m", "engine.llm.activation_steering.worker", "--probe", cwd=str(PROJECT_ROOT),
                    env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                try:
                    output, errors = await asyncio.wait_for(process.communicate(), timeout=120)
                except asyncio.TimeoutError:
                    process.kill()        # a probe stuck importing torch is not left running
                    await process.wait()
                    raise
                info = json.loads(output.decode().strip().splitlines()[-1]) if output.strip() else \
                    {"error": errors.decode(errors="replace")[-500:]}
            except (OSError, asyncio.TimeoutError, ValueError) as exc:
                info = {"error": f"{type(exc).__name__}: {exc}"}
            info["python"] = python
            info["ok"] = bool(info.get("torch") and info.get("transformers"))
            self._probe_cache[python] = info
        return self._probe_cache[python] if self._probe_cache[python]["ok"] else self._probe_cache.pop(python)  # a failure is not cached: the next load retries (review 2026-10-29)

    async def _gpu(self):
        if self._gpu_probe is None:
            from engine.llm.residency.memory_planner import query_gpu_memory
            self._gpu_probe = query_gpu_memory
        return await self._gpu_probe()

    def _reserve_mb(self, total_mb: int) -> int:
        configured = int(getattr(self._settings, "vram_reserve_mb", 0) or 0)
        return configured if configured > 0 else max(512, int(total_mb * 0.05))

    async def plan_device(self, item: SteeredModel) -> str:
        """cpu or cuda for this model; frees Ollama's VRAM if that makes it fit; SteeringError if it cannot fit."""
        return (await self.plan_load(item))[0]

    def _keep_plan(self, item: SteeredModel, folder: ModelFolder):
        """INF-9: the nf4_keep KeepPlan of steering.nf4_keep_bf16 for this model (an empty one when not 4-bit)."""
        from engine.llm.activation_steering import nf4_keep
        mode = nf4_keep.normalise(getattr(self._settings, "nf4_keep_bf16", "off"))
        if item.quantization != "4bit" or mode == "off":
            return nf4_keep.KeepPlan()
        return nf4_keep.keep_plan(nf4_keep.read_config(folder.path), mode)

    def decode_spec(self, item: SteeredModel) -> dict:
        """INF-7 / INF-8: the load's keys for the own decode loop; {} when steering.decode_loop is off (the load of
        before, the worker never imports the loop). decode_int4 only with the loop and only for a 4-bit model."""
        mode = str(getattr(self._settings, "decode_loop", "off") or "off").strip().lower()
        if mode in ("off", "false", "none", ""):
            return {}
        spec = {"decode_loop": "own"}
        if getattr(self._settings, "decode_int4", False) is True and item.quantization == "4bit":
            spec["decode_int4"] = True
        return spec

    def keep_bf16(self, item: SteeredModel, folder: ModelFolder) -> tuple[str, int]:
        """INF-9: (steering.nf4_keep_bf16 mode applied to this 4-bit model, its extra MB); ("off", 0) otherwise."""
        plan = self._keep_plan(item, folder)
        if not plan.modules:
            if plan.reason:
                logger.info("%s: nf4_keep_bf16 not applied (%s)", item.name, plan.reason)
            return "off", 0
        return plan.mode, plan.extra_mb

    def vram_estimate(self, item: SteeredModel, folder: ModelFolder) -> dict | None:
        """INF-9: the VRAM the settings page shows for a model (None on the cpu device): the load's weights, and the
        extra MB of the layers kept in bf16 when steering.nf4_keep_bf16 applies to it (kept only when free)."""
        if item.device == "cpu":
            return None
        plan = self._keep_plan(item, folder)
        mb = folder.estimated_vram_mb(item.quantization)
        return {"mb": mb, "kept_bf16": plan.mode if plan.modules else "off", "kept_bf16_extra_mb": plan.extra_mb,
                "with_kept_mb": mb + plan.extra_mb}

    async def plan_load(self, item: SteeredModel) -> tuple[str, str]:
        """(device, nf4_keep_bf16 mode): the layers kept in bf16 only when their extra memory is free too, else the
        plain NF4 load (logged); SteeringError when even that cannot fit. The extra never unloads Ollama's models by
        itself: they are unloaded only when the plain NF4 load needs it (then the extra is checked again)."""
        folder = self.validate(item)
        if item.device == "cpu":
            return "cpu", "off"
        gpu = await self._gpu()
        if not gpu.available:
            if item.device == "cuda" or item.quantization != "none":
                raise SteeringError(msg("No supported GPU detected: set the device of {model} to cpu", model=item.name))
            return "cpu", "off"
        need = folder.estimated_vram_mb(item.quantization) + self._reserve_mb(gpu.total_mb)
        keep, extra = self.keep_bf16(item, folder)
        if extra and gpu.free_mb >= need + extra:
            return "cuda", keep
        device = await self._fit(item, gpu, need)
        if extra:
            free = gpu.free_mb if gpu.free_mb >= need else (await self._gpu()).free_mb   # after an Ollama unload
            if free >= need + extra:
                return device, keep
            logger.info("%s: %d MB free, the layers kept in bf16 need %d MB more than plain NF4 (%d MB): plain NF4 "
                        "load", item.name, free, extra, need)
        return device, "off"

    async def _fit(self, item: SteeredModel, gpu, need: int) -> str:
        """cuda when need MB are free (after unloading Ollama's models if that makes room); SteeringError if not."""
        if gpu.free_mb >= need:
            return "cuda"
        try:
            held = sum((r.get("size_vram") or 0) for r in await self._ollama.loaded_models(max_age=0)) // (1024 * 1024)
        except Exception:
            held = 0
        if held and gpu.free_mb + held >= need:
            logger.info("Unloading the Ollama models to make room for %s (%d MB needed)", item.name, need)
            await self._ollama.unload_all()
            for _ in range(20):
                gpu = await self._gpu()
                if gpu.free_mb >= need:
                    return "cuda"
                await asyncio.sleep(0.5)
        raise SteeringError(msg(
            "{model} needs about {need} MB of VRAM but {free} MB are free: choose 8bit or 4bit quantization, "
            "a smaller model, or the cpu device", model=item.name, need=need, free=gpu.free_mb))

    async def _ensure_worker(self, item: SteeredModel) -> WorkerProcess:
        async with self._lock:
            worker = self._worker
            if worker and not worker.alive:
                logger.warning("The steering worker exited unexpectedly: restarting it")
                await self._stop_worker()
                worker = None
            if worker and self._worker_model == item.name:
                return worker
            if worker:
                await self._stop_worker()              # another model: free its memory before loading the new one
            probe = await self.probe()
            if not probe.get("ok"):
                raise SteeringError(msg(
                    "Steered models need torch and transformers in the worker environment ({python}): {error}",
                    python=probe.get("python") or "?", error=probe.get("error") or "missing packages"))
            device, keep = await self.plan_load(item)
            from engine.llm.activation_steering import backend   # WorkerProcess read on the package (tests replace it)

            worker = backend.WorkerProcess(probe["python"], self._data_dir / "steering-worker.log", int(getattr(self._settings, "port", 0) or 0))
            spec = item.worker_spec(device)
            if keep != "off":
                spec["nf4_keep_bf16"] = keep                  # INF-9 (absent when off: the load of before)
            spec.update(self.decode_spec(item))               # INF-7 / INF-8 (nothing when off)
            # From start() on, ANY way out but success (a cancelled turn, a start-up timeout, a failed load) stops
            # the process: an orphan worker would hold its VRAM until the engine stops
            try:
                worker.start()
                await worker.wait_ready(float(getattr(self._settings, "startup_timeout_s", 120) or 120))
                timeout = httpx.Timeout(float(getattr(self._settings, "startup_timeout_s", 600) or 600), connect=10)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(f"{worker.base_url}/load", headers=worker.headers, json=spec)
                if response.status_code != 200:
                    raise SteeringError(msg("The steered model could not be loaded: {error}",
                                            error=_error_text(response)))
            except BaseException as exc:
                await asyncio.shield(_stop_quietly(worker))
                if isinstance(exc, (SteeringError, asyncio.CancelledError)) or not isinstance(exc, httpx.HTTPError):
                    raise
                raise SteeringError(msg("The steered model could not be loaded: {error}", error=exc)) from exc
            worker.loaded, worker.device = spec, device
            self._worker, self._worker_model = worker, item.name
            if device == "cuda":
                self._ollama.gpu.add_release_hook(self.release_gpu)
            if self._watchdog is None or self._watchdog.done():
                self._watchdog = asyncio.create_task(self._watch())
            logger.info("Steered model %s loaded on %s (direction: %s)", item.name, device, item.direction or "none")
            return worker

    async def _stop_worker(self) -> None:
        worker, self._worker, self._worker_model = self._worker, None, None
        self._ollama.gpu.remove_release_hook(self.release_gpu)
        if worker:
            await asyncio.shield(worker.stop())   # finishes even if the caller is cancelled: no orphan (review 2026-10-29)
            logger.info("Steering worker stopped")

    async def _watch(self) -> None:
        """Stops the worker after steering.idle_timeout_s without answers (frees VRAM and RAM)."""
        idle_limit = float(getattr(self._settings, "idle_timeout_s", 600) or 0)
        while self._worker is not None:
            await asyncio.sleep(5)
            if idle_limit and not self._active and time.time() - self._last_used > idle_limit:
                async with self._lock:
                    if not self._active:
                        await self._stop_worker()

    async def release_gpu(self) -> None:
        """GPU taken exclusively by a ComfyUI generation: the worker frees its VRAM (it restarts on the next answer)."""
        if self._release_before_generation and self._worker is not None:
            async with self._lock:
                await self._stop_worker()

    async def shutdown(self) -> None:
        if self._watchdog:
            self._watchdog.cancel()
        async with self._lock:
            await self._stop_worker()

    def status(self) -> dict:
        worker = self._worker
        kept = ((worker.loaded or {}).get("nf4_keep_bf16") if worker else None) or "off"   # INF-9: what the load used
        return {"running": bool(worker and worker.alive), "model": self._worker_model,
                "device": worker.device if worker else None, "active": self._active, "kept_bf16": kept}

    # ------------------------------------------------------------------ #
    # Chat (Ollama-compatible subset)
    # ------------------------------------------------------------------ #

    def _request_body(self, item: SteeredModel, messages: list[dict], tools: list[dict] | None, think: bool | None,
                      options: dict | None) -> dict:
        scales = self.scales(item.name)
        return {
            "messages": to_template_messages(messages), "tools": tools or None, "enable_thinking": think,
            "options": dict(options or {}), "max_context": item.max_context,
            "max_new_tokens": int(getattr(self._settings, "max_new_tokens", 2048) or 2048),
            "steering": {"ffn": scales["ffn"], "attn": scales["attn"],
                         "schedule": None if item.name in self._live else item.schedule},
        }

    async def chat_stream(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                          think: bool | None = None, options: dict | None = None) -> AsyncIterator[dict[str, Any]]:
        """Same chunks as OllamaClient.chat_stream (content / thinking fragments, then a final chunk with the counts)."""
        item = self.get(model)
        if item is None:
            raise SteeringError(msg("Model not available: {model}. Import it or choose another one.", model=model))
        body = self._request_body(item, messages, tools, think, options)
        tool_names = {(t.get("function") or {}).get("name") for t in tools or []} - {None}
        # Parameter schemas: the values of XML-format calls keep their declared types (strings stay strings)
        tool_schemas = {(t.get("function") or {}).get("name"): (t.get("function") or {}).get("parameters")
                        for t in tools or []}
        from engine.llm.residency.gpu_coordinator import shared_use    # counted as "steering" (RT-2)

        async with shared_use(self._ollama.gpu, "steering"):
            # One answer at a time: loading another steered model never stops an answer being written
            async with self._generation_lock:
                worker = await self._ensure_worker(item)
                self._active += 1
                self._last_used = time.time()
                try:
                    async for chunk in self._stream(worker, model, body, tool_names, tool_schemas):
                        yield chunk
                finally:
                    self._active = max(0, self._active - 1)
                    self._last_used = time.time()

    async def _stream(self, worker: WorkerProcess, model: str, body: dict, tool_names: set[str],
                      tool_schemas: dict | None = None):
        timeout = httpx.Timeout(float(getattr(self._settings, "request_timeout_s", 900) or 900), connect=10)
        splitter = OutputSplitter(parse_tools=bool(tool_names))
        final: dict = {}
        prompt_tokens = 0
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", f"{worker.base_url}/generate", headers=worker.headers, json=body) as response:
                if response.status_code != 200:
                    raise SteeringError(msg("Steering worker error: {error}",
                                            error=_error_text(response, (await response.aread()).decode(errors="replace"))))
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    kind = event.get("type")
                    if kind == "start":
                        splitter.in_think = bool(event.get("in_think"))
                        prompt_tokens = int(event.get("prompt_tokens") or 0)
                    elif kind == "token":
                        for part in splitter.feed(event.get("text") or ""):
                            yield _chunk(model, *part)
                    elif kind == "error":
                        raise SteeringError(msg("Steering worker error: {error}", error=event.get("error")))
                    elif kind == "done":
                        final = event
        for part in splitter.finish():
            yield _chunk(model, *part)
        message: dict[str, Any] = {"role": "assistant", "content": ""}
        if splitter.tool_text:
            parse = self._parse_tool_calls or (lambda text, *_: ([], text))
            calls, cleaned = parse(splitter.tool_text, tool_names, tool_schemas)
            if cleaned:
                yield _chunk(model, "content", cleaned)
            if calls:
                message["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]
        if not final:
            raise SteeringError(msg("The steering worker stopped before the end of the answer"))
        yield {"model": model, "message": message, "done": True, "done_reason": final.get("done_reason", "stop"),
               "prompt_eval_count": final.get("prompt_eval_count") or prompt_tokens,
               "eval_count": final.get("eval_count") or 0, **{k: final[k] for k in DURATIONS if final.get(k)}}

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   think: bool | None = None, options: dict | None = None) -> dict[str, Any]:
        """Same result as OllamaClient.chat (the `message` field)."""
        content, thinking, calls = [], [], None          # joined once (I218 P1-4: no copy of the text per token)
        async for chunk in self.chat_stream(model, messages, tools, think, options):
            part = chunk.get("message") or {}
            content.append(part.get("content") or "")
            thinking.append(part.get("thinking") or "")
            if part.get("tool_calls"):
                calls = part["tool_calls"]
        message: dict[str, Any] = {"role": "assistant", "content": "".join(content), **({"tool_calls": calls} if calls else {})}
        if text := "".join(thinking):
            message["thinking"] = text
        return message


def attach_steering_backend(services: ModelAccess, parse_tool_calls: Callable | None = None):
    """Creates the backend and registers it with the Ollama client and the model registry (no-op without models)."""
    settings = services.settings
    backend = SteeringBackend(settings.steering, services.ollama, settings.paths.data_dir, parse_tool_calls=parse_tool_calls,
                              release_before_generation=settings.comfyui.free_llm_vram_before)
    services.ollama.add_backend(backend)
    services.models.extra_sources.append(backend.model_infos)
    return backend
