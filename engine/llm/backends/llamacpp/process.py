"""The llama-server process: finding the binary, starting, health, crashes."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import httpx


from engine.llm.backends.llamacpp.common import (BackendUnavailable, GpuOutOfMemory, LOAD_ERROR, ModelIncompatible,
                                                logger)
from engine.llm.backends.llamacpp.server_log import ServerMemory, parse as parse_memory
from engine.core.platform import spawn


BINARY_NAME = "llama-server"
# Conventional places of a llama.cpp built from source (only looked at, never created)
CONVENTIONAL_BINARIES = ("~/llama.cpp/build/bin/llama-server", "~/llama.cpp/llama-server")
CRASH_WINDOW_S = 600
MAX_LOG_TAIL = 1 << 20                            # bytes of a start-up's own log read to find a model-loading error
REQUEST_LOG_TAIL = 256 << 10                      # bytes of a running server's log read after a failed request
MAX_CRASHES = 3
HEALTH_POLL_S = 1.0
WEIGHT_FLAGS = ("-m", "--model", "--model-draft", "-md", "--mmproj")   # the files a start reads (RT-5 load profile)


# ---------------------------------------------------------------------------
# Server process
# ---------------------------------------------------------------------------

class LlamaServerProcess:
    """One llama-server child process (started by CarlEgid, never one already running)."""

    def __init__(self, args: list[str], log_file: Path, host: str, port: int, model: str, context: int,
                 cpu_moe_layers: int):
        self.args, self.model, self.context, self.cpu_moe_layers = args, model, context, cpu_moe_layers
        self.base_url = f"http://{host}:{port}"
        self._log_file = log_file
        self._log_offset = 0                          # where this run's output starts in the shared log
        self._process: subprocess.Popen | None = None
        self.started_at = 0.0
        self.vram_mb = 0                              # GPU memory it took at start (measured; 0 = unknown)
        self.kv_pool = None                           # its KV layout (kv_pool.KvPool), set by the backend
        self.calibration = None                       # its -t / -tb / -ub choice (calibration.search.Choice)
        self.gpu_layers: int | None = None            # its -ngl (None = every layer, or chosen by llama.cpp's --fit)
        self.gpu_fit = None                           # its GPU plan of a local dense model (local_gpu.FitRun), if any
        self.model_layers: int | None = None          # of how many layers (llama.cpp printed it; None = unknown)
        self.fit_confirmed = False                    # a first request was served (its VRAM measured once)
        self.served_temporary = False                 # a temporary chat used it: its cache is not saved (gpu_regrow.py)
        self.speculation = "none"                     # what it speculates with (speculation_kind.mode_of)
        self.speculation_kind = None                  # the request kind that chose it (speculation_per_turn)
        self.speculation_why = ""                     # why the drafter rule kept or left out its drafter ("" = none)
        self.speed_machine = ""                       # the machine key its speeds are recorded under
        self.env: dict[str, str] | None = None        # the child's environment (None = the engine's; the reranker
                                                      # server hides the GPUs: engine/knowledge/reranker_server.py)
        self.load_watch = None                        # its load measured (engine/llm/engines/load_profile.py; None:
                                                      # engines.load_profile off, or a server the backend did not plan)

    @property
    def weights(self) -> list[str]:
        """The weights files of this start: the model, its draft, its projector."""
        return [self.args[i + 1] for i, part in enumerate(self.args[:-1]) if part in WEIGHT_FLAGS]

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    def start(self) -> None:
        logger.info("Starting llama-server: %s", " ".join(self.args))
        from engine.core.temporary_scope import outside
        with outside():                                 # it serves every chat: never a temporary chat's folders
            self._log_file.parent.mkdir(parents=True, exist_ok=True)
            self._log_offset = self._log_file.stat().st_size if self._log_file.exists() else 0
            with self._log_file.open("ab") as log_handle:
                # it dies with the engine, also on SIGKILL (orphans.py: one left behind held the GPU for 27 hours)
                from engine.llm.backends.llamacpp.orphans import with_parent_death
                self._process = subprocess.Popen(with_parent_death(self.args), stdout=log_handle,
                                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                                 start_new_session=True, env=self.env)
        self.started_at = time.time()
        if self.load_watch is not None:
            self.load_watch.log_offset = self._log_offset
            self.load_watch.started(self._process.pid)

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    async def healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                return (await client.get(f"{self.base_url}/health")).status_code == 200
        except httpx.HTTPError:
            return False

    async def wait_ready(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if not self.alive:
                memory = self.memory()
                if memory.oom:                          # before the load error: "error loading model: unable to
                    raise GpuOutOfMemory(               # allocate CUDA0 buffer" is memory, not an unreadable model
                        f"llama-server ran out of GPU memory at startup: see {self._log_file}", memory.failed_mb)
                load_error = self._load_error()
                if load_error:
                    raise ModelIncompatible(f"this llama-server cannot read the model ({load_error})")
                raise BackendUnavailable(f"llama-server exited at startup: see {self._log_file}")
            if self.load_watch is not None:
                self.load_watch.sample()
            if await self.healthy():
                return
            await asyncio.sleep(HEALTH_POLL_S)
        await self.stop()
        raise BackendUnavailable(f"llama-server did not become ready within {timeout_s:.0f}s: see {self._log_file}")

    def run_output(self, tail: bool = False) -> str:
        """This run's output (only what was written after start()): its start, or its last REQUEST_LOG_TAIL bytes."""
        try:
            with self._log_file.open("rb") as handle:
                start = self._log_offset
                if tail:
                    start = max(start, handle.seek(0, os.SEEK_END) - REQUEST_LOG_TAIL)
                handle.seek(start)
                return handle.read(MAX_LOG_TAIL).decode("utf-8", "replace")
        except OSError:
            return ""

    def memory(self, tail: bool = False) -> ServerMemory:
        """What this run printed about GPU memory (server_log.py)."""
        return parse_memory(self.run_output(tail))

    def _load_error(self) -> str:
        """The model-loading error this run printed, if any."""
        found = LOAD_ERROR.search(self.run_output())
        return found.group(0).strip() if found else ""

    async def stop(self) -> None:
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(asyncio.to_thread(process.wait), timeout=20)
        except asyncio.TimeoutError:
            process.kill()
            await asyncio.to_thread(process.wait)


# ---------------------------------------------------------------------------
# Backend
# ---------------------------------------------------------------------------

@dataclass
class Detection:
    model: str
    status: str                           # available | not_applicable | missing_binary | error
    reason: str
    is_moe: bool = False
    size_mb: int = 0
    available_vram_mb: int = 0
    cpu_moe_layers: int | None = None
    block_count: int = 0
    gguf_path: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def find_binary(configured: str = "", which: Callable[[str], str | None] = shutil.which) -> str | None:
    """llama-server from the configured path, the PATH, or a conventional build folder (never installed)."""
    if configured:
        path = Path(os.path.expanduser(configured))
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        found = which(configured)
        return found
    found = which(BINARY_NAME)
    if found:
        return found
    for candidate in CONVENTIONAL_BINARIES:
        path = Path(os.path.expanduser(candidate))
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


async def _program_output(command: list[str], timeout_s: float) -> bytes:
    """stdout + stderr of a short command; asyncio.TimeoutError (after killing it) when it does not end in time."""
    process = await spawn.start(*command, stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.STDOUT)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=timeout_s)
    except BaseException:
        if process.returncode is None:
            process.kill()                # never left running (a hung --help, a cancelled start-up)
            await asyncio.shield(process.wait())
        raise
    return output


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0
