"""
RT-9 (engines.llamacpp_router, off by default): llama.cpp's router mode as the manager of CarlEgid's llama-server.
router_preset.py writes its command line and its preset; this module runs it for the backend
(backend.router, set by engine/llm/engines/throughput.py; None = CarlEgid's own manager, as before).

At a request (ServerLifecycleMixin._ensure_server, the backend's lock held) the router serves the model when
everything applies, else None and CarlEgid's own start goes on exactly as before:
  - this build lists the router's options (router_preset.supported);
  - the model has a preset section (a local model or one opted in, readable, not extended with YaRN, its options all
    writable as preset keys) and the catalogue context of that section holds the request;
  - the GPU was measured (the margin is the reserve CarlEgid keeps on it; unknown = not used).
Then: a server CarlEgid started itself is stopped first (never under a running request: BackendBusy, as a swap is
today), the router is started (or started again when the catalogue's preset changed and no request runs), CarlEgid's
own Ollama models leave the GPU, the model is loaded (POST /models/load) and waited for (GET /models), and the
backend's server becomes a RouterSlot: the router's address, the model's name in every request ("model" field,
route_name). A swap to another model leaves the first one to the router (it unloads the least recently used model
when the next one would not leave the margin free); an idle stop, a release for a generation or the engine's stop
stops the whole router (every model, the GPU given back as today). A load the router reports failed, or one that is
not loaded in time, is BackendUnavailable (the call falls back as before).
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

from engine.llm.backends.llamacpp import router_preset
from engine.llm.backends.llamacpp.common import BackendBusy, BackendUnavailable, logger
from engine.llm.backends.llamacpp.process import LlamaServerProcess

LOAD_TIMEOUT_S = 300.0
POLL_S = 0.5
FOLDER = "llamacpp_router"


def _status(entry: dict) -> str:
    """A model's state in GET /models: "loaded", "loading", "unloaded", "failed" (a dict {"value": ...} or a word)."""
    status = entry.get("status")
    if isinstance(status, dict):
        status = status.get("value") or status.get("status")
    return str(status or "").lower()


class RouterSlot(LlamaServerProcess):
    """The backend's server while the router serves `model`: the router's address and process, the model's name."""

    def __init__(self, host: "RouterHost", model: str, context: int, args: list[str]):
        process = host.process
        super().__init__(args, host.log_file, host.address[0], host.address[1], model, context, 0)
        self._host = host
        self.route_name = model                      # the "model" field of every request (backend.chat_stream)
        self.started_at = time.time()
        self.fit_confirmed = True                    # llama.cpp's own --fit placed it: nothing of CarlEgid to confirm
        self._log_offset = getattr(process, "_log_offset", 0)

    @property
    def alive(self) -> bool:
        return self._host.alive and self.model in self._host.loaded

    @property
    def pid(self) -> int | None:
        return self._host.pid

    def start(self) -> None:                         # the router started it
        return None

    async def stop(self) -> None:
        """An idle stop, a release or the engine's stop: the whole router (every model it holds)."""
        await self._host.stop()


class RouterHost:
    def __init__(self, backend: Any, data_dir: Path, models_max: int = router_preset.MODELS_MAX):
        self._backend = backend
        self.folder = Path(data_dir) / "engines" / FOLDER          # its preset (data/engines: never backed up)
        self.log_file = Path(data_dir) / "engines" / "llamacpp-router.log"
        self.models_max = models_max
        self.process: LlamaServerProcess | None = None
        self.address: tuple[str, int] = ("127.0.0.1", 0)
        self.loaded: set[str] = set()
        self._preset = ""
        self._free_before_mb = 0
        self._warned: set[str] = set()
        self.loads: list[dict] = []                   # each load timed (RT-10's comparison reads them)

    # ------------------------------------------------------------------ the process
    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.alive

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process is not None else None

    @property
    def base_url(self) -> str:
        return f"http://{self.address[0]}:{self.address[1]}"

    async def stop(self) -> None:
        process, self.process = self.process, None
        self.loaded.clear()
        if process is not None:
            await process.stop()
            logger.info("llama-server router stopped")

    async def _start(self, binary: str, features: Any, preset: str, margin: int, free_mb: int) -> None:
        from engine.llm.backends.llamacpp.server_args import free_port

        await self.stop()
        self._free_before_mb = int(free_mb or 0)     # the GPU before the router: what it holds is measured from it
        self.folder.mkdir(parents=True, exist_ok=True)
        file = self.folder / "preset.ini"
        from engine.core.atomic_write import atomic_write

        atomic_write(file, preset)
        host = "127.0.0.1"
        port = free_port(host)
        args = router_preset.router_args(binary, str(file), host=host, port=port, margin=margin, features=features,
                                         models_max=self.models_max)
        process = LlamaServerProcess(args, self.log_file, host, port, "\x00router", 0, 0)
        process.start()
        self.process, self.address, self._preset = process, (host, port), preset
        timeout = float(getattr(self._backend._settings, "startup_timeout_s", 300) or 300)
        try:
            await process.wait_ready(timeout)
        except BaseException:
            await self.stop()
            raise

    # ------------------------------------------------------------------ the preset
    async def section(self, model: str, binary: str, features: Any) -> tuple[dict[str, str], int] | None:
        """(the preset keys, the context) of `model`, None when the router cannot serve it (module docstring)."""
        from engine.llm.backends.llamacpp.local_models import local_args
        from engine.llm.backends.llamacpp.server_args import build_server_args
        from engine.llm.backends.llamacpp.switches import switch_args

        backend = self._backend
        if backend._yarn.get(model):
            return None
        try:
            profile = await backend.profile(model)
            if not profile.gguf_path or not os.access(profile.gguf_path, os.R_OK):
                return None
            local = backend.local_model(model) or backend._dense_opt_in(model, profile, None)
            if local is None and not (profile.is_moe and backend.opted_in(model)):
                return None
            context = backend._context_for(profile, 0)
            speculation = backend._local_speculation(local, features) if local else await backend.speculation(features)
            extra = (local_args(local, features, backend._chat_template_file(model, local)) if local else []) + \
                switch_args(backend._settings, features, local) + list(getattr(backend._settings, "extra_args", None)
                                                                       or [])
            args = build_server_args(binary, profile, host="127.0.0.1", port=0, context=context, cpu_moe_layers=0,
                                     features=features, cache_type=backend._cache_type(model),
                                     flash_attn=bool(getattr(backend._settings, "flash_attn", True)),
                                     parallel=int(getattr(backend._settings, "parallel", 1) or 1),
                                     threads=int(getattr(backend._settings, "threads", 0) or 0), extra_args=extra,
                                     speculation=speculation, pool=backend.kv_pool(features))
            return router_preset.section(args[1:]), context
        except (ValueError, OSError, BackendUnavailable) as exc:
            self._warn(model, f"{model} stays on CarlEgid's own llama-server manager: {exc}")
            return None

    async def _preset_of(self, binary: str, features: Any, model: str) -> str:
        """The preset of the whole catalogue: every local model and every model opted in that the router can serve,
        and `model` (a model the engine selector chose for this turn)."""
        backend, sections = self._backend, {}
        for name in dict.fromkeys([*getattr(backend, "_local_models", {}), *sorted(backend.enabled_models), model]):
            found = await self.section(name, binary, features)
            if found is not None:
                sections[name] = found[0]
        return router_preset.preset_text(sections)

    def _warn(self, key: str, text: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            logger.warning("llama.cpp router: %s", text)

    # ------------------------------------------------------------------ a request
    async def ensure(self, model: str, wanted: int) -> str | None:
        """The router's address once `model` is loaded in it; None = CarlEgid's own manager serves it (as before).
        Called with the backend's lock held."""
        backend, wanted = self._backend, int(wanted or 0)
        slot = backend._server
        if isinstance(slot, RouterSlot) and slot.model == model and slot.alive and slot.context >= wanted:
            return self.base_url                     # the model in use: nothing to look at
        binary = backend.binary()
        if not binary:
            return None
        features = await backend.features(binary)
        if not router_preset.supported(features):
            self._warn("\x00build", "this llama-server lists no router mode (--models-preset): its own manager")
            return None
        found = await self.section(model, binary, features)
        gpu = await backend._gpu()
        margin = router_preset.margin_mb(gpu.total_mb, backend._reserve_mb(gpu.total_mb)) if gpu.available else None
        if found is None or found[1] < wanted or margin is None:
            if self.alive:                       # CarlEgid's own start needs the GPU the router holds
                if backend._active:
                    raise BackendBusy("the llama.cpp router is busy with another request")
                await self._leave(backend)
            return None
        if slot is not None and not isinstance(slot, RouterSlot):
            if backend._active:
                raise BackendBusy("llama-server is busy with another request")
            await backend._stop_server(keep=True)
        if not self.alive or model not in self.loaded:
            preset = await self._preset_of(binary, features, model)
            if not self.alive or preset != self._preset:
                if self.alive and backend._active:
                    raise BackendBusy("the llama.cpp router is busy with another request")
                await self._leave(backend)
                await self._start(binary, features, preset, margin, (await backend._gpu()).free_mb)
            if model not in self.loaded:
                await backend._unload_ollama_models(None)      # CarlEgid's own models only (never another program's)
                await self._load(model)
        slot = RouterSlot(self, model, found[1], list(self.process.args))
        slot.vram_mb = await backend._measured_vram_mb(self._free_before_mb)   # all the router holds
        backend._server = slot
        backend._ollama.gpu.add_release_hook(backend.release_gpu)
        if backend._watchdog is None or backend._watchdog.done():
            backend._watchdog = asyncio.create_task(backend._watch())
        return self.base_url

    async def _leave(self, backend: Any) -> None:
        """The router stopped for CarlEgid's own start (the backend forgets the slot it held)."""
        if isinstance(backend._server, RouterSlot):
            backend._server = None
        await self.stop()

    async def _load(self, model: str) -> None:
        """POST /models/load, then GET /models until it is loaded (BackendUnavailable: failed, or not in time)."""
        began = time.monotonic()
        from engine.core.platform.http_client import make_client

        async with make_client("local", timeout=30) as client:
            reply = await client.post(f"{self.base_url}/models/load", json={"model": model})
            if reply.status_code >= 400 and "already" not in reply.text.lower():
                raise BackendUnavailable(f"the llama.cpp router refused to load {model}: {reply.text[:200]}")
            deadline = began + LOAD_TIMEOUT_S
            while time.monotonic() < deadline:
                if not self.alive:
                    raise BackendUnavailable("the llama.cpp router exited while loading a model")
                listed = (await client.get(f"{self.base_url}/models")).json()
                states = {str(entry.get("id") or entry.get("name") or ""): _status(entry)
                          for entry in (listed.get("data") if isinstance(listed, dict) else listed) or []}
                self.loaded = {name for name, state in states.items() if state == "loaded"}
                if model in self.loaded:
                    self.loads.append({"model": model, "seconds": round(time.monotonic() - began, 3),
                                       "resident": sorted(self.loaded)})
                    logger.info("llama.cpp router loaded %s in %.1f s (resident: %s)", model,
                                time.monotonic() - began, ", ".join(sorted(self.loaded)))
                    return
                if states.get(model) == "failed":
                    raise BackendUnavailable(f"the llama.cpp router could not load {model}: see {self.log_file}")
                await asyncio.sleep(POLL_S)
        raise BackendUnavailable(f"the llama.cpp router did not load {model} within {LOAD_TIMEOUT_S:.0f} s")


__all__ = ["RouterHost", "RouterSlot"]
