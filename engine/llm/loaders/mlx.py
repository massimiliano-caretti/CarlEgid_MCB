"""
MLX folders as chat models (UNS-27, model_folders.mlx, off by default): macOS on Apple silicon only.

    mlx_status(settings)    {"available", "reason", "python"}: on any other machine "not available here", cleanly; on
                            a Mac without mlx-lm, which Python lacks it (CarlEgid never installs it)
    MlxServer               mlx-lm's own OpenAI-compatible server (python -m mlx_lm.server), one model at a time on
                            127.0.0.1, started on the first request (lazy), stopped after model_folders.
                            mlx_idle_timeout_s of inactivity (the unified memory goes back to the rest)
    MlxBackend              the OpenAI-compatible backend's wire and stream on that server: names "<folder>:mlx"
                            for every chat folder of the models folder (hf_folder.inspect: MLX-quantised or not, mlx-lm
                            reads both); local, so no remote gate and no "leaves this computer" mark

The platform checks and the program start are injectable (tests run them with fakes on any machine).
"""

from __future__ import annotations

import asyncio
import glob
import logging
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess
from engine.llm.backends.openai_compatible.backend import OpenAICompatibleBackend
from engine.llm.backends.openai_compatible.endpoints import Endpoint
from engine.core.platform import spawn

logger = logging.getLogger(__name__)

MLX_SOURCE = "mlx"
NAME_TAG = ":mlx"
ENDPOINT = "mlx"


def apple_silicon(system: str | None = None, machine: str | None = None) -> bool:
    return (system or sys.platform) == "darwin" and (machine or platform.machine()) == "arm64"


def _has_mlx_lm(python: Path) -> bool:
    """Cheap filesystem check: mlx_lm in that interpreter's site-packages (nothing imported)."""
    prefix = python.parent.parent
    return any(Path(site, "mlx_lm").is_dir() for site in glob.glob(str(prefix / "lib" / "python3*" / "site-packages")))


def find_mlx_python(configured: str = "", current: str | None = None) -> str | None:
    """model_folders.mlx_python, else this interpreter, else a sibling conda / mamba environment with mlx-lm."""
    if configured:
        path = Path(os.path.expanduser(configured))
        return str(path) if path.is_file() else None
    here = Path(current or sys.executable)
    if _has_mlx_lm(here):
        return str(here)
    prefix = here.parent.parent
    envs = prefix.parent if prefix.parent.name == "envs" else prefix / "envs"
    for candidate in sorted(envs.glob("*/bin/python")):
        if _has_mlx_lm(candidate):
            return str(candidate)
    return None


def mlx_status(settings: Any, *, system: str | None = None, machine: str | None = None,
               finder: Callable[[str], str | None] = find_mlx_python) -> dict:
    config = getattr(settings, "model_folders", None)
    if not apple_silicon(system, machine):
        return {"available": False, "python": None,
                "reason": msg("Not available here: MLX runs only on macOS with Apple silicon")}
    python = finder(str(getattr(config, "mlx_python", "") or ""))
    if not python:
        return {"available": False, "python": None,
                "reason": msg("mlx-lm is not installed in any Python of this Mac (CarlEgid never installs it): "
                              "install it yourself, or set model_folders.mlx_python")}
    if not getattr(config, "mlx", False):
        return {"available": False, "python": python, "reason": msg("Off: switch on model_folders.mlx")}
    return {"available": True, "python": python, "reason": ""}


def entry_name(folder_name: str) -> str:
    import re
    return re.sub(r"[^a-z0-9._-]+", "-", folder_name.lower()).strip("-") + NAME_TAG


class MlxServer:
    """One mlx_lm.server child process (only ever started by CarlEgid)."""

    def __init__(self, python: str, *, idle_s: float = 600, startup_s: float = 300, launcher=None,
                 transport: httpx.AsyncBaseTransport | None = None, log_file: Path | None = None):
        self.python, self.idle_s, self.startup_s = python, float(idle_s), float(startup_s)
        self._launcher = launcher or self._launch
        self._transport = transport
        self._log_file = log_file
        self.process: Any = None
        self.model = ""
        self.port = 0
        self.last_used = 0.0
        self.busy = 0                                         # requests in progress (never stopped under one)
        self._timer: asyncio.TimerHandle | None = None
        self._lock = asyncio.Lock()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def command(self, model_path: str, port: int) -> list[str]:
        return [self.python, "-m", "mlx_lm.server", "--model", model_path, "--host", "127.0.0.1", "--port", str(port)]

    async def _launch(self, command: list[str]):
        handle = open(self._log_file, "ab") if self._log_file else asyncio.subprocess.DEVNULL   # noqa: SIM115
        try:
            return await spawn.start(*command, stdout=handle, stderr=asyncio.subprocess.STDOUT,
                                     stdin=asyncio.subprocess.DEVNULL, start_new_session=True)
        finally:
            if self._log_file:
                handle.close()

    def alive(self) -> bool:
        return self.process is not None and getattr(self.process, "returncode", None) is None

    async def ensure(self, model_path: str) -> str:
        """The server's address with this model loaded (started, or restarted for another model)."""
        async with self._lock:
            self.last_used = time.monotonic()
            if self.alive() and self.model == model_path:
                return self.base_url
            await self.stop()
            from engine.llm.activation_steering.backend.worker_process import free_port

            self.port = free_port()
            self.process = await self._launcher(self.command(model_path, self.port))
            self.model = model_path
            await self._wait_ready()
            return self.base_url

    async def _wait_ready(self) -> None:
        deadline = time.monotonic() + self.startup_s
        from engine.core.platform.http_client import make_client

        options: dict[str, Any] = {"transport": self._transport} if self._transport is not None else {}
        async with make_client("local", timeout=5.0, **options) as client:
            while time.monotonic() < deadline:
                if not self.alive():
                    raise RuntimeError(msg("The MLX server stopped while loading {model}", model=self.model))
                try:
                    if (await client.get(f"{self.base_url}/models")).status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.5)
        await self.stop()
        raise RuntimeError(msg("The MLX server did not start in {seconds} s", seconds=int(self.startup_s)))

    async def stop(self) -> None:
        process, self.process, self.model = self.process, None, ""
        if process is None or getattr(process, "returncode", None) is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=10)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()

    def touch(self) -> None:
        """A request ended: the idle stop is armed again (one timer, no polling)."""
        self.last_used = time.monotonic()
        if self._timer is not None:
            self._timer.cancel()
        loop = asyncio.get_running_loop()
        self._timer = loop.call_later(self.idle_s, lambda: loop.create_task(self.stop_if_idle()))

    async def stop_if_idle(self) -> bool:
        if self.alive() and not self.busy and time.monotonic() - self.last_used >= self.idle_s:
            await self.stop()
            return True
        return False


class MlxBackend(OpenAICompatibleBackend):
    """The MLX folders through the OpenAI-compatible wire, on CarlEgid's own mlx_lm.server."""

    def __init__(self, server: MlxServer, folders: dict[str, dict], ollama: Any = None, *, default_context: int = 16384,
                 transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(None, ollama, default_context=default_context, transport=transport,
                         credentials=lambda name: (server.base_url, ""))
        self.server = server
        self.folders = dict(folders)                          # name -> {path, context, vision}
        self._entry = Endpoint(name=ENDPOINT, base_url="", list_models=False, tools=True, vision=False, timeout_s=900)
        self._endpoints = {ENDPOINT: self._entry}

    def handles(self, model: str, messages: list[dict] | None = None) -> bool:
        return model in self.folders

    def is_remote(self, model: str) -> bool:                  # local: never the remote gate's business
        return False

    def routable(self, model: str) -> bool:
        return False

    def destination(self, model: str) -> str:
        return msg("{model} on this computer (MLX)", model=model)

    def _resolve(self, model: str):
        found = self.folders.get(model)
        return (self._entry, found["path"]) if found else None

    def model_infos(self) -> list:
        from engine.llm.catalogue.model_registry import ModelInfo

        infos = []
        for name, found in self.folders.items():
            context = int(found.get("context") or self.default_context)
            infos.append(ModelInfo(name=name, source=MLX_SOURCE, provider=MLX_SOURCE, capabilities=["tools"],
                                   context_length=context, gguf_path=found["path"]))
            note = getattr(self._ollama, "note_model_context", None)
            if note is not None:
                note(name, context)
        return infos

    async def chat_stream(self, *args, **kwargs):
        self.server.busy += 1
        try:
            async for piece in super().chat_stream(*args, **kwargs):
                yield piece
        finally:
            self.server.busy -= 1
            self.server.touch()

    async def chat(self, *args, **kwargs):
        self.server.busy += 1
        try:
            return await super().chat(*args, **kwargs)
        finally:
            self.server.busy -= 1
            self.server.touch()

    async def _prepared(self, model, messages, tools, options, *, stream, format, think=None):
        found = self.folders.get(model)
        if found is None:
            from engine.llm.backends.openai_compatible import errors
            raise errors.from_status(ENDPOINT, model, 404, "")
        await self.server.ensure(found["path"])
        return await super()._prepared(model, messages, tools, options, stream=stream, format=format, think=think)


def _context_of(path: str) -> int:
    import json
    try:
        config = json.loads(Path(path, "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    text = config.get("text_config") if isinstance(config.get("text_config"), dict) else config
    value = text.get("max_position_embeddings") if isinstance(text, dict) else None
    return int(value) if isinstance(value, int) and value > 0 else 0


def attach_mlx(services: ModelAccess, *, status: dict | None = None, launcher=None,
               transport: httpx.AsyncBaseTransport | None = None) -> MlxBackend | None:
    """model_folders.mlx on a Mac with mlx-lm: every chat folder of the models folder as "<folder>:mlx" (None elsewhere)."""
    settings = services.settings
    status = status or mlx_status(settings)
    if not status["available"]:
        logger.info("MLX folders not offered: %s", status["reason"])
        return None
    from engine.llm.loaders.folders import folders_of

    folders = {entry_name(found.name): {"path": found.path, "context": _context_of(found.path)}
               for found in folders_of(services).scan() if found.chat}
    config = settings.model_folders
    server = MlxServer(status["python"], idle_s=config.mlx_idle_timeout_s, startup_s=config.mlx_startup_timeout_s,
                       launcher=launcher, transport=transport,
                       log_file=Path(settings.paths.data_dir) / "logs" / "mlx_server.log")
    backend = MlxBackend(server, folders, services.ollama, default_context=settings.ollama.num_ctx, transport=transport)
    services.ollama.add_backend(backend)
    services.models.extra_sources.append(backend.model_infos)
    return backend


__all__ = ["MLX_SOURCE", "MlxBackend", "MlxServer", "apple_silicon", "attach_mlx", "entry_name", "find_mlx_python",
           "mlx_status"]
