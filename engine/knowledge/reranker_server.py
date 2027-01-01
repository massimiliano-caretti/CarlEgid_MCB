"""
The reranker's own llama-server (`--reranking`, POST /v1/rerank): a reranker GGUF (Qwen3-Reranker, bge-reranker...)
scored by llama.cpp, the "llamacpp" backend of engine/knowledge/reranker.py.

The engine's Python has no torch and Ollama has no rerank API: llama-server is the one real cross-encoder CarlEgid can
run everywhere. It reuses the llama.cpp backend's facilities (engine/llm/backends/llamacpp/): the build chosen for this
computer (llamacpp.binary, else builds.py's choice), the child process (process.LlamaServerProcess: started by
CarlEgid, never one already running), a free local port (server_args.free_port), the --help probe of the options.

  CPU by default   knowledge.reranker_gpu_layers 0: the GPUs are hidden from the child (CUDA_VISIBLE_DEVICES="",
                   --device none when the build lists it, -ngl 0), so it never takes the chat model's VRAM and takes
                   no GPU use; > 0 (or -1 = every layer) offloads layers, then a ComfyUI generation stops it first
                   (gpu_coordinator release hook), and its start and each request are shared GPU uses: it never
                   loads its model under a generation, and a request never asks a server a generation stopped (it
                   starts again for the next search). The chat model comes first (engine/llm/residency/helper_gpu.py:
                   a HelperLease without its own generation hook): a chat turn whose model is not whole in VRAM, a
                   chat model's load that would not fit and a slow mode stop it too (never during a request).
  lazy             started at the first rerank, never at the engine's start, in the background: a search waits for
                   the start at most the request's limit (LlamaRerankConfig.request_limit_s: 3x
                   knowledge.reranker_budget_s, 15 s at least), then keeps the fused order (RerankNotReady) while
                   the server goes on starting for the next search; a search stopped while it waits, with no other
                   search waiting, stops the start (no server left for nobody). Stopped after
                   knowledge.reranker_idle_s without a request (0 = with the engine only) and with the engine.
  one call         every candidate in one /v1/rerank request; each (query, passage) pair fits one slot of
                   SLOT_TOKENS (the query and the passages are cut so that even one token per character fits).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from engine.core.platform import spawn

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
SLOT_TOKENS = 2048                   # tokens of one (query, passage) pair: one server slot, one physical batch
PAIR_OVERHEAD_TOKENS = 160           # the reranker's prompt template around the query and the passage
PAIR_OVERHEAD_CHARS = 400            # the same template counted in characters (the speed is measured in characters)
MIN_CANDIDATES = 4                   # a time budget never reranks fewer than these
PROBE_AFTER_S = 120.0                # a CPU too busy to rerank even those: measured again after this
START_TIMEOUT_S = 120.0
REQUEST_TIMEOUT_S = 120.0
MIN_LIMIT_S = 15.0                   # a request's limit (and a search's wait for the start) with a budget: at least
HELP_TIMEOUT_S = 30.0
DEFAULT_THREADS_CAP = 8
GGUF_SCAN_DEPTH = ("*.gguf", "*/*.gguf", "*/*/*.gguf", "*/*/*/*.gguf")   # a models folder or a Hub cache snapshot
RERANK_HINTS = ("rerank", "cross-encoder", "ms-marco")
CPU_ENV = {"CUDA_VISIBLE_DEVICES": "", "HIP_VISIBLE_DEVICES": "", "ROCR_VISIBLE_DEVICES": ""}


# --------------------------------------------------------------------------- #
# Configuration and detection
# --------------------------------------------------------------------------- #

@dataclass
class LlamaRerankConfig:
    binary: Callable[[], str | None]          # the llama-server to run (the llama.cpp backend's choice)
    models_dirs: list[Path] = field(default_factory=list)
    log_file: Path = Path("llamacpp-reranker.log")
    context: int = 4096
    threads: int = 0                          # 0 = min(8, half of the logical CPUs)
    gpu_layers: int = 0                       # 0 = CPU only (GPUs hidden); -1 = every layer; N = N layers
    idle_s: float = 300.0
    budget_s: float = 5.0                     # seconds a rerank may take: fewer passages at the measured speed
    timeout_s: float = 0.0                    # a request's limit (0 = 3x the budget, at least 15 s; 60 s without budget)
    # RT-7 engines.small_model_coexistence (engine/llm/residency/coexistence.py): async (gguf, tokens, stop) -> True
    # when a CPU reranker may start on the GPU beside the llama-server for this run. None = as configured
    placer: Callable[..., Any] | None = None

    @property
    def on_cpu(self) -> bool:
        return int(self.gpu_layers) == 0

    @property
    def request_limit_s(self) -> float:
        """A request's limit, and how long a search waits for the server's start: timeout_s, else 3x the budget
        (MIN_LIMIT_S at least), else 4x MIN_LIMIT_S without a budget."""
        if float(self.timeout_s or 0) > 0:
            return float(self.timeout_s)
        budget = float(self.budget_s or 0)
        return max(MIN_LIMIT_S, budget * 3) if budget > 0 else MIN_LIMIT_S * 4


def default_threads() -> int:
    return max(1, min(DEFAULT_THREADS_CAP, (os.cpu_count() or 4) // 2))


def find_reranker_gguf(configured: str = "", roots: list[Path] | tuple[Path, ...] = ()) -> str | None:
    """
    A reranker GGUF: knowledge.reranker_model when it is a .gguf file (or a folder holding one), else the first one
    found up to 4 levels down in the roots (the models folder, the Hub cache) whose file or folder name says
    "rerank" (q8_0 first, then the smaller). Never downloaded; None when there is none.
    """
    if configured:
        path = Path(os.path.expanduser(configured))
        if path.is_file() and path.suffix.lower() == ".gguf":
            return str(path)
        if path.is_dir():
            return _best([found for pattern in GGUF_SCAN_DEPTH for found in path.glob(pattern)])
        return None
    found = []
    for root in roots:
        root = Path(os.path.expanduser(str(root)))
        if not root.is_dir():
            continue
        for pattern in GGUF_SCAN_DEPTH:
            for path in root.glob(pattern):
                parts = str(path.relative_to(root)).lower()
                if any(hint in parts for hint in RERANK_HINTS):
                    found.append(path)
    return _best(found)


def _best(paths: list[Path]) -> str | None:
    usable = []
    for path in paths:
        name = path.name.lower()
        if "mmproj" in name or ("-of-" in name and "-00001-of-" not in name):   # a projector, a later shard
            continue
        try:
            usable.append(("q8_0" not in name, path.stat().st_size, str(path)))
        except OSError:
            continue
    return min(usable)[2] if usable else None


def llama_server_binary(llamacpp_settings: Any, backend: Any = None) -> str | None:
    """The llama.cpp backend's build when it is attached, else the same choice made here (llamacpp.binary, builds)."""
    if backend is not None and hasattr(backend, "binary"):
        return backend.binary()
    from engine.llm.backends.llamacpp import process
    configured = str(getattr(llamacpp_settings, "binary", "") or "")
    if configured:
        return process.find_binary(configured)
    from engine.llm.backends.llamacpp.hardware import hardware
    build = hardware(llamacpp_settings, shutil.which, tuple(process.CONVENTIONAL_BINARIES), None).choice.build
    return build.path if build else None


def llama_config(settings: Any, backend: Any = None) -> LlamaRerankConfig:
    """The reranker server's configuration from the root settings (knowledge.reranker_*, paths, llamacpp)."""
    knowledge, paths = settings.knowledge, settings.paths
    roots = [Path(paths.models_dir)]
    from engine.knowledge.reranker import hub_cache_dirs
    roots += hub_cache_dirs()
    return LlamaRerankConfig(
        binary=lambda: llama_server_binary(getattr(settings, "llamacpp", None), backend), models_dirs=roots,
        log_file=Path(paths.data_dir) / "llamacpp-reranker.log",
        context=int(getattr(knowledge, "reranker_context", 4096) or 4096),
        threads=int(getattr(knowledge, "reranker_threads", 0) or 0),
        gpu_layers=int(getattr(knowledge, "reranker_gpu_layers", 0) or 0),
        idle_s=float(getattr(knowledge, "reranker_idle_s", 300) or 0),
        budget_s=float(getattr(knowledge, "reranker_budget_s", 5) or 0), placer=_placer(settings, backend))


def _placer(settings: Any, backend: Any) -> Callable[..., Any] | None:
    """RT-7: the GPU beside the llama-server when it measurably fits (engines.small_model_coexistence; off: None)."""
    if backend is None or not getattr(getattr(settings, "engines", None), "small_model_coexistence", False):
        return None
    from functools import partial

    from engine.llm.residency.coexistence import reranker_beside
    return partial(reranker_beside, backend)


def passage_limit(context: int, query: str, cap: int) -> int:
    """Characters of a passage so that the pair fits one slot even at one token per character (CJK, code)."""
    slot = min(SLOT_TOKENS, max(512, int(context)))
    return max(200, min(cap, slot - PAIR_OVERHEAD_TOKENS - len(query)))


# --------------------------------------------------------------------------- #
# The server
# --------------------------------------------------------------------------- #

async def _post_json(url: str, payload: dict, timeout_s: float) -> dict:
    from engine.core.platform.http_client import LOCAL, make_client
    async with make_client(LOCAL, timeout=timeout_s) as client:
        response = await client.post(url, json=payload)
        if response.status_code != 200:
            raise RuntimeError(f"llama-server /v1/rerank answered {response.status_code}: {response.text[:300]}")
        return response.json()


async def _help_text(binary: str, env: dict | None) -> str:
    process = await spawn.start(binary, "--help", stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.STDOUT, env=env)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=HELP_TIMEOUT_S)
    except BaseException:
        if process.returncode is None:
            process.kill()
            await asyncio.shield(process.wait())
        raise
    return output.decode(errors="replace")


def _default_process(args: list[str], log_file: Path, port: int, model: str, context: int, env: dict | None):
    from engine.llm.backends.llamacpp.process import LlamaServerProcess
    process = LlamaServerProcess(args, log_file, HOST, port, model, context, 0)
    process.env = env
    return process


def scores_from(reply: dict, count: int) -> list[float]:
    """The scores of /v1/rerank (results [{index, relevance_score}], any order) in the order of the documents."""
    results = reply.get("results") if isinstance(reply, dict) else None
    if not isinstance(results, list):
        raise ValueError("llama-server /v1/rerank: no results")
    scores: list[float | None] = [None] * count
    for item in results:
        index = int(item.get("index", -1))
        if 0 <= index < count:
            scores[index] = float(item.get("relevance_score", item.get("score")))
    if any(score is None for score in scores):
        raise ValueError(f"llama-server /v1/rerank scored {sum(s is not None for s in scores)} of {count} passages")
    return [float(score) for score in scores]


class RerankTimeout(RuntimeError):
    """The server did not answer in time (a loaded CPU): the fused order this time, the server stays."""


class RerankNotReady(RuntimeError):
    """The server was not ready within the request's limit (its first start, a start after an idle stop or a
    generation): the fused order this time, the server goes on starting for the next search."""


class RerankerServer:
    """One llama-server --reranking child for one GGUF: started on the first request, stopped when idle."""

    _lease = None                                 # helper_gpu.HelperLease with GPU layers asked (made at its start)

    def __init__(self, gguf: str, config: LlamaRerankConfig, gpu=None, *, post=None, help_text=None,
                 process_factory=None, port_finder=None, clock=time.monotonic):
        self.gguf, self.config, self._gpu = gguf, config, gpu
        self._post = post or _post_json
        self._help_text = help_text or _help_text
        self._process_factory = process_factory or _default_process
        self._port_finder = port_finder
        self._clock = clock
        self._process = None
        self._lock = asyncio.Lock()
        self._active = 0
        self._last_used = 0.0
        self._watcher: asyncio.Task | None = None
        self._starting: asyncio.Task | None = None      # the start in the background (it outlives a search)
        self._start_error: BaseException | None = None  # its failure, when no search waited for it any more
        self._waiting = 0                               # searches waiting for that start now
        self.started_s = 0.0                      # seconds the last start took (load + ready)
        self._cpu_config: LlamaRerankConfig | None = None   # RT-7: the configuration of before a GPU placement
        self.chars_per_s = 0.0                    # measured scoring speed (0 = not measured yet)
        self.measured_at = 0.0

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.alive

    @property
    def device(self) -> str:
        return "cpu" if self.config.on_cpu else "gpu"

    def env(self) -> dict | None:
        return {**os.environ, **CPU_ENV} if self.config.on_cpu else None

    async def args(self, binary: str, port: int) -> list[str]:
        """The command line: --reranking, one slot per SLOT_TOKENS, physical batch = one slot, no prompt RAM cache."""
        from engine.llm.backends.llamacpp.server_args import parse_help
        try:
            features = parse_help(await self._help_text(binary, self.env()))
        except (OSError, asyncio.TimeoutError) as exc:
            raise RuntimeError(f"could not read the options of {binary}: {exc}") from exc
        flag = next((name for name in ("--reranking", "--rerank") if features.has(name)), None)
        if flag is None:
            raise RuntimeError(f"{binary} has no --reranking option (an older llama.cpp build)")
        context = max(SLOT_TOKENS, int(self.config.context))
        slots = max(1, context // SLOT_TOKENS)
        threads = int(self.config.threads) or default_threads()
        args = [binary, "-m", self.gguf, "--host", HOST, "--port", str(port), flag, "-c", str(slots * SLOT_TOKENS),
                "-np", str(slots), "-b", str(SLOT_TOKENS), "-ub", str(SLOT_TOKENS), "-t", str(threads),
                "-ngl", str(int(self.config.gpu_layers) if int(self.config.gpu_layers) >= 0 else 999)]
        if self.config.on_cpu and features.has("--device"):
            args += ["--device", "none"]
        if features.has("--cache-ram"):
            args += ["--cache-ram", "0"]          # no prompt cache in RAM (8 GB by default): every query is new
        if features.has("--no-webui"):
            args += ["--no-webui"]
        return args

    async def _ensure(self) -> str:
        async with self._lock:
            if self.running:
                return self._process.base_url
            if self._process is not None:                    # it died: started again (logged by the caller)
                await self.stop_locked()
            binary = await asyncio.to_thread(self.config.binary)
            if not binary:
                raise RuntimeError("llama-server not found")
            if self._port_finder is None:
                from engine.llm.backends.llamacpp.server_args import free_port
                port = free_port(HOST)
            else:
                port = self._port_finder()
            await self._place()
            args = await self.args(binary, port)
            started = self._clock()
            process = self._process_factory(args, self.config.log_file, port, Path(self.gguf).name,
                                            int(args[args.index("-c") + 1]), self.env())
            starting = asyncio.ensure_future(asyncio.to_thread(process.start))
            try:
                await asyncio.shield(starting)
                await process.wait_ready(START_TIMEOUT_S)
            except BaseException:
                if not starting.done():          # stopped while its thread starts the program: it starts all
                    await asyncio.wait({starting})   # the same, in its own session, so it is waited for and stopped
                await process.stop()
                raise
            self._process, self.started_s = process, self._clock() - started
            self._last_used = self._clock()
            logger.info("Reranker llama-server ready in %.1f s on the %s: %s", self.started_s, self.device.upper(),
                        Path(self.gguf).name)
            if not self.config.on_cpu and self._gpu is not None:
                self._gpu.add_release_hook(self.stop)          # a generation takes the whole GPU: stopped first
                if self._cpu_config is None:                   # layers asked (RT-7's placement: coexistence.py)
                    self._chat_lease().holding(True, generation_hook=False)
            if self.config.idle_s > 0 and (self._watcher is None or self._watcher.done()):
                self._watcher = asyncio.create_task(self._watch())
            return process.base_url

    def affordable(self, query: str, passages: list[str], budget_s: float, timeout_s: float = 0.0) -> int:
        """
        How many of the passages fit the time budget at the speed measured so far (all of them before a measure; at
        least MIN_CANDIDATES). 0 when even those would not finish within timeout_s (a CPU busy with other work): no
        rerank until PROBE_AFTER_S have passed since that measure, then MIN_CANDIDATES measure it again.
        """
        if budget_s <= 0 or not self.chars_per_s:
            return len(passages)
        allowed, total, floor = 0, 0.0, min(MIN_CANDIDATES, len(passages))
        seconds = [(len(query) + len(passage) + PAIR_OVERHEAD_CHARS) / self.chars_per_s for passage in passages]
        for cost in seconds:
            total += cost
            if total > budget_s:
                break
            allowed += 1
        too_slow = timeout_s > 0 and sum(seconds[:floor]) > timeout_s
        if too_slow and self._clock() - self.measured_at < PROBE_AFTER_S:
            return 0
        return max(floor, allowed)

    async def rerank(self, query: str, passages: list[str], timeout_s: float = REQUEST_TIMEOUT_S) -> list[float]:
        """Scores of the passages (higher = more relevant), in their order. Raises on any failure (RerankTimeout
        when it took longer than timeout_s: the server stays, the speed measured is lowered; RerankNotReady when the
        server was not ready within config.request_limit_s: it goes on starting)."""
        await self._started(self.config.request_limit_s)
        async with self._gpu_use():
            if not self.running:                  # stopped since (a generation took the GPU, it died): no request
                self._start()
                raise RerankNotReady("llama-server stopped meanwhile: it starts again for the next search")
            base_url = self._process.base_url
            self._active += 1
            started = self._clock()
            chars = sum(len(query) + len(passage) + PAIR_OVERHEAD_CHARS for passage in passages)
            try:
                payload = {"query": query, "documents": passages, "top_n": len(passages)}
                try:
                    reply = await asyncio.wait_for(self._post(f"{base_url}/v1/rerank", payload, timeout_s), timeout_s)
                except (asyncio.TimeoutError, TimeoutError) as exc:
                    self._measured(chars, max(timeout_s, self._clock() - started), slow=True)
                    raise RerankTimeout(f"no answer within {timeout_s:.0f} s for {len(passages)} passages") from exc
                except Exception as exc:
                    if "Timeout" in type(exc).__name__:                  # httpx's ReadTimeout, PoolTimeout...
                        self._measured(chars, max(timeout_s, self._clock() - started), slow=True)
                        raise RerankTimeout(str(exc) or "timed out") from exc
                    raise
            finally:
                self._active -= 1
                self._last_used = self._clock()
        scores = scores_from(reply, len(passages))
        self._measured(chars, self._clock() - started)
        return scores

    async def _started(self, wait_s: float) -> None:
        """Returns once the server runs: a start in the background waited for at most wait_s (RerankNotReady). The
        failure of a start no search waited for any more is raised here, at the next search."""
        if self.running:
            return
        error, self._start_error = self._start_error, None
        if error is not None:
            raise error
        starting = self._start()
        self._waiting += 1
        try:
            await asyncio.wait({starting}, timeout=wait_s)
        except asyncio.CancelledError:
            if self._waiting == 1 and not starting.done():   # stopped, no other search waits: the start ends (and
                starting.cancel()                            # stops the program it began: no server for nobody)
                await asyncio.wait({starting})
            raise
        finally:
            self._waiting -= 1
        if not starting.done():
            raise RerankNotReady(f"llama-server not ready within {wait_s:.0f} s: it goes on starting for the next "
                                 "search")
        self._start_error = None                     # this search reports it
        starting.result()

    def _start(self) -> asyncio.Task:
        """The start in the background, one at a time."""
        if self._starting is None or self._starting.done():
            self._starting = asyncio.ensure_future(self._start_now())
            self._starting.add_done_callback(self._start_done)
        return self._starting

    async def _start_now(self) -> str:
        async with self._gpu_use():                  # with GPU layers: never started under a generation
            return await self._ensure()

    def _start_done(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            self._start_error = task.exception()

    @contextlib.asynccontextmanager
    async def _gpu_use(self):
        """With GPU layers the start and each request are shared GPU uses (a ComfyUI generation waits for them,
        they wait for it); on the CPU nothing is taken."""
        if self.config.on_cpu or self._gpu is None:
            yield
        else:
            from engine.llm.residency.gpu_coordinator import shared_use    # counted as "rerank" (runtime coordinator)

            async with shared_use(self._gpu, "rerank"):
                if self._lease is not None:
                    self._lease.last_used = time.monotonic()
                yield

    def _chat_lease(self):
        """Its helper_gpu lease: the chat model's releases (helper_gpu.release_idle / give_way) stop it."""
        if self._lease is None:
            from engine.llm.residency.helper_gpu import HelperLease
            self._lease = HelperLease("reranker llama-server", self.release)
        return self._lease

    def _measured(self, chars: int, seconds: float, slow: bool = False) -> None:
        """Characters scored per second: the mean of this call and the earlier ones; a call that timed out replaces
        it (its speed is at most this one: a CPU busy with other work)."""
        if seconds <= 0 or chars <= 0:
            return
        speed = chars / seconds
        self.chars_per_s = speed if slow or not self.chars_per_s else (self.chars_per_s + speed) / 2
        self.measured_at = self._clock()

    async def stop_if_idle(self) -> bool:
        """Stops the server after idle_s without a request (none in progress). True when it stopped it now."""
        if self._process is None or self._active or self.config.idle_s <= 0:
            return False
        if self._clock() - self._last_used < self.config.idle_s:
            return False
        async with self._lock:
            if self._active or self._process is None:
                return False
            logger.info("Reranker llama-server stopped after %.0f s idle", self.config.idle_s)
            await self.stop_locked()
            return True

    async def release(self) -> int:
        """Settings > release: stops the server now unless a request uses it (1 when it stopped)."""
        if self._process is None or self._active:
            return 0
        async with self._lock:
            if self._active or self._process is None:
                return 0
            logger.info("Reranker llama-server stopped (Settings > release)")
            await self.stop_locked()
            return 1

    async def _watch(self) -> None:
        period = max(1.0, min(30.0, self.config.idle_s / 4))
        while self._process is not None:
            await asyncio.sleep(period)
            if await self.stop_if_idle():
                return

    async def _place(self) -> None:
        """RT-7 (config.placer): a CPU reranker starts with every layer on the GPU for this run when its weights, cache
        and buffers fit beside the llama-server; it gives way to a chat model (coexistence.py) and decides again at
        its next start."""
        if self.config.placer is None or not self.config.on_cpu:
            return
        tokens = max(1, max(SLOT_TOKENS, int(self.config.context)) // SLOT_TOKENS) * SLOT_TOKENS
        if await self.config.placer(self.gguf, tokens, self.stop):
            self._cpu_config, self.config = self.config, replace(self.config, gpu_layers=-1)

    async def stop_locked(self) -> None:
        process, self._process = self._process, None
        if self._cpu_config is not None:             # placed on the GPU for that run: as configured again
            from engine.llm.residency.coexistence import forget
            forget(self.stop)
            self.config, self._cpu_config = self._cpu_config, None
        if self._gpu is not None:
            self._gpu.remove_release_hook(self.stop)
        if self._lease is not None:
            self._lease.holding(False)
        if process is not None:
            await process.stop()

    async def stop(self) -> None:
        async with self._lock:
            await self.stop_locked()

    async def shutdown(self) -> None:
        if self._watcher is not None and not self._watcher.done():
            self._watcher.cancel()
        if self._starting is not None and not self._starting.done():
            self._starting.cancel()                  # a start in the background stops the program it began
            await asyncio.wait({self._starting})
        await self.stop()
