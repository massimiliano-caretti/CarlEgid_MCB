"""
Reranking of the fused candidates of a document search with a small cross-encoder (Qwen3-Reranker, bge-reranker).

A cross-encoder reads the question and each excerpt TOGETHER, so it judges relevance much better than the
embedding distance; it is too slow for the whole index, so it only reorders the top 20-30 fused candidates.

Backends, detected and never downloaded (`knowledge.reranker: auto` tries them in this order):
  llamacpp a reranker GGUF (`knowledge.reranker_model` when it is a .gguf, else one with "rerank" in its file or
           folder name in paths.models_dir or the Hugging Face cache) served by CarlEgid's own llama-server with
           --reranking (engine/knowledge/reranker_server.py): on the CPU by default, so it never takes the chat
           model's VRAM; started at the first rerank, stopped when idle. Needs only llama.cpp's llama-server.
           On the CPU (reranker_gpu_layers: 0) auto skips it: about 1.5 s a passage there (measured 2026-12-08,
           Qwen3-Reranker-0.6B Q8_0, idle CPU), so only `knowledge.reranker: llamacpp` uses it.
  local    sentence-transformers (CrossEncoder) or FlagEmbedding (FlagReranker) installed in the engine's Python,
           with a reranker model ALREADY on disk: `knowledge.reranker_model` (name or folder) or a bge-reranker /
           cross-encoder found in the Hugging Face cache. It runs on the GPU only when the free VRAM covers the chat
           model's planned footprint plus its own (helper_gpu.room_here; without the engine's services the free VRAM
           alone), otherwise on the CPU (fewer candidates, shorter excerpts) so it never pushes the chat model out.
           On the GPU (helper_gpu.GpuResident) each rerank is a shared GPU use and the model is dropped when a
           generation, a chat model's load or a chat turn needs the VRAM (never during a rerank) and after
           LOCAL_GPU_IDLE_S unused; the next rerank loads it again.
  ollama   an installed Ollama model with "rerank" in its name (e.g. a Qwen3-Reranker build), asked "yes"/"no"
           per excerpt; used only when it fits next to the loaded models (engine/llm/residency/residency.py).
  none     the fused order stays (search() is unchanged).

Setting `knowledge.reranker`: auto (the first available) | llamacpp | local | ollama (only that one) | off. A backend
that fails is logged once and left out for FAILURE_COOLDOWN_S (auto: the next one is used, in the same search).
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

LLAMACPP, LOCAL, OLLAMA = "llamacpp", "local", "ollama"
MODES = ("auto", LLAMACPP, LOCAL, OLLAMA, "off")
MAX_PASSAGE_CHARS = 1600
CPU_MAX_CANDIDATES = 16
CPU_MAX_PASSAGE_CHARS = 900
GPU_HEADROOM_MB = 600
LOCAL_GPU_IDLE_S = 120.0                  # the local model on the GPU is dropped after this long unused
DETECT_TTL_S = 300
FAILURE_COOLDOWN_S = 600
LLAMACPP_CPU_MAX_CANDIDATES = 16          # llama-server on the CPU (scripts/bench/reranker_live_check.py); fewer when
LLAMACPP_CPU_PASSAGE_CHARS = 900          # knowledge.reranker_budget_s would be exceeded at the measured speed
QUERY_CHARS = 600
OLLAMA_RERANK_PROMPT = (
    "Judge whether the Document answers the Query. Answer only \"yes\" or \"no\".\n\n"
    "Query: {query}\n\nDocument: {document}"
)
NAME_HINTS = ("reranker", "rerank", "cross-encoder", "ms-marco")


@dataclass
class RerankerStatus:
    backend: str | None = None
    model: str = ""
    device: str = ""
    reason: str = ""
    path: str = ""                            # llamacpp: the GGUF file

    @property
    def available(self) -> bool:
        return self.backend is not None

    def to_dict(self) -> dict:
        return {"available": self.available, "backend": self.backend, "model": self.model, "device": self.device,
                "reason": self.reason, "path": self.path}


def hub_cache_dirs() -> list[Path]:
    roots = []
    if os.environ.get("HF_HUB_CACHE"):
        roots.append(Path(os.environ["HF_HUB_CACHE"]))
    if os.environ.get("HF_HOME"):
        roots.append(Path(os.environ["HF_HOME"]) / "hub")
    roots += [Path.home() / ".cache" / "huggingface" / "hub", Path.home() / ".cache" / "torch" / "sentence_transformers"]
    return [root for root in roots if root.is_dir()]


def find_local_reranker(configured: str = "") -> str | None:
    """Name (Hub id found in the cache) or folder of a reranker model already on disk; None when there is none."""
    if configured:
        path = Path(os.path.expanduser(configured))
        if path.is_dir():
            return str(path)
        cache_name = "models--" + configured.replace("/", "--")
        if any((root / cache_name).is_dir() for root in hub_cache_dirs()):
            return configured
        return None
    found: list[str] = []
    for root in hub_cache_dirs():
        for entry in sorted(root.iterdir()):
            name = entry.name.lower()
            if entry.is_dir() and any(hint in name for hint in NAME_HINTS):
                found.append(entry.name[len("models--"):].replace("--", "/") if entry.name.startswith("models--")
                             else str(entry))
    # Smaller first: base before large, v2-m3 is multilingual
    found.sort(key=lambda n: (("large" in n.lower()) * 2 + ("m3" not in n.lower()), n))
    return found[0] if found else None


def local_library() -> str | None:
    for module in ("sentence_transformers", "FlagEmbedding"):
        if importlib.util.find_spec(module) is not None:
            return module
    return None


class Reranker:
    def __init__(self, mode: str = "auto", configured_model: str = "", client=None, residency=None,
                 gpu_probe=None, max_candidates: int = 24, llama=None, server_factory=None):
        self.mode = mode if mode in MODES else "auto"
        self.configured_model = configured_model or ""
        self.max_candidates = max(2, int(max_candidates))
        self._client = client
        self._residency = residency
        self._gpu_probe = gpu_probe
        self._llama = llama                     # reranker_server.LlamaRerankConfig (None: no llamacpp backend)
        self._server_factory = server_factory   # (gguf, config, gpu) -> RerankerServer (the tests give a fake)
        self._server = None                     # the reranker_server.RerankerServer of the GGUF in use
        self._status: RerankerStatus | None = None
        self._checked_at = 0.0
        self._failed: dict[str, float] = {}     # backend -> until when it is left out (it failed)
        self._warned: set[str] = set()
        self._model = None                      # loaded local model
        self._local_device = ""                 # where it was loaded (cpu | cuda)
        self._load_lock = asyncio.Lock()
        self._resident = None                   # helper_gpu.GpuResident of the local model, made at its first load

    # ------------------------------------------------------------------ #
    # Detection
    # ------------------------------------------------------------------ #

    async def _ollama_reranker(self) -> str | None:
        if self._client is None:
            return None
        try:
            models = await self._client.list_models()
        except Exception:
            return None
        names = [m.get("name") or m.get("model") or "" for m in models or []]
        wanted = self.configured_model
        if wanted and wanted in names:
            return wanted
        candidates = [name for name in names if "rerank" in name.lower()]
        return candidates[0] if candidates else None

    def _wanted(self, backend: str) -> bool:
        return self.mode in ("auto", backend) and time.monotonic() >= self._failed.get(backend, 0.0)

    def _llama_detect(self) -> tuple[str | None, str | None]:
        """(GGUF, llama-server) of the llamacpp backend; None for what is missing (no binary looked up without GGUF)."""
        from engine.knowledge.reranker_server import find_reranker_gguf
        configured = self.configured_model
        if configured and not configured.lower().endswith(".gguf") and not Path(os.path.expanduser(configured)).is_dir():
            return None, None                       # a Hub id or an Ollama name: another backend's model
        gguf = find_reranker_gguf(configured, self._llama.models_dirs)
        return gguf, (self._llama.binary() if gguf else None)

    async def status(self, refresh: bool = False) -> RerankerStatus:
        if self.mode == "off":
            return RerankerStatus(reason="off")
        if self._status is not None and not refresh and time.monotonic() - self._checked_at < DETECT_TTL_S:
            return self._status
        status, reasons = RerankerStatus(reason="no reranker model installed"), []
        cpu_auto = self._llama is not None and self.mode == "auto" and self._llama.on_cpu
        if cpu_auto and self._wanted(LLAMACPP):     # measured 2026-12-08: ~1.5 s a passage on the CPU, +5 s a search
            reasons.append("the llama.cpp reranker on the CPU: only with knowledge.reranker: llamacpp (slow)")
        elif self._llama is not None and self._wanted(LLAMACPP):
            try:
                gguf, binary = await asyncio.to_thread(self._llama_detect)
            except Exception as exc:                # never breaks a search: the next backend
                gguf, binary = None, None
                self._warn_once(f"Reranker GGUF detection failed: {exc}")
            if gguf and binary:
                status = RerankerStatus(LLAMACPP, Path(gguf).stem, "cpu" if self._llama.on_cpu else "gpu",
                                        f"llama-server {binary}", gguf)
            elif gguf:
                reasons.append(f"reranker GGUF {Path(gguf).name} found but no llama-server")
        if not status.available and self._wanted(LOCAL):
            library = local_library()
            model = await asyncio.to_thread(find_local_reranker, self.configured_model) if library else None
            if library and model:
                status = RerankerStatus(LOCAL, model, "", f"{library}")
            elif not library:
                reasons.append("sentence-transformers not installed")
        if not status.available and self._wanted(OLLAMA):
            ollama_model = await self._ollama_reranker()
            if ollama_model:
                status = RerankerStatus(OLLAMA, ollama_model, "ollama", "")
            else:
                reasons.append("no reranker in Ollama")
        if not status.available and reasons:
            status.reason = "; ".join(reasons)
        self._status, self._checked_at = status, time.monotonic()
        return status

    # ------------------------------------------------------------------ #
    # Scoring
    # ------------------------------------------------------------------ #

    async def _device(self) -> str:
        """cuda only when the free VRAM leaves room (the model is small, ~0.3-1.2 GB); otherwise the CPU."""
        try:
            import torch                                              # noqa: F401 (only to know if CUDA exists)
            if not torch.cuda.is_available():
                return "cpu"
        except Exception:
            return "cpu"
        if self._gpu_probe is None:
            return "cpu"
        try:
            gpu = await self._gpu_probe()
        except Exception:
            return "cpu"
        need = 1200 if "large" in (self._status.model if self._status else "").lower() else 700
        if not gpu.available or gpu.free_mb < need + GPU_HEADROOM_MB:
            return "cpu"
        from engine.llm.residency import helper_gpu

        why = helper_gpu.refused("auto") or await helper_gpu.room_here(need)     # the reserve is its headroom
        if why:
            logger.info("Local reranker on the CPU (the GPU is the chat model's): %s", why)
            return "cpu"
        return "cuda"

    def _drop_local(self) -> None:
        """The GPU is wanted (helper_gpu.GpuResident.release): the local model is forgotten, loaded again later."""
        self._model, self._local_device = None, ""

    def _load_local(self, model: str, device: str):
        if importlib.util.find_spec("sentence_transformers") is not None:
            from sentence_transformers import CrossEncoder
            try:
                return CrossEncoder(model, device=device, local_files_only=True)
            except TypeError:                                      # older releases: no local_files_only argument
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                return CrossEncoder(model, device=device)
        from FlagEmbedding import FlagReranker
        os.environ.setdefault("HF_HUB_OFFLINE", "1")              # never download
        return FlagReranker(model, use_fp16=device == "cuda", devices=[device])

    async def _local_scores(self, query: str, passages: list[str]) -> list[float]:
        if self._resident is None:
            from engine.llm.residency.helper_gpu import GpuResident
            self._resident = GpuResident("local reranker", self._drop_local, LOCAL_GPU_IDLE_S)
        with self._resident.counted():                        # never dropped for the GPU during a rerank
            async with self._load_lock:
                if self._model is None:
                    device = await self._device()
                    self._model = await asyncio.to_thread(self._load_local, self._status.model, device)
                    self._local_device = device
                    self._resident.placed(device)
                self._status.device = self._local_device
            cpu = self._local_device == "cpu"
            limit = CPU_MAX_PASSAGE_CHARS if cpu else MAX_PASSAGE_CHARS
            pairs = [[query, passage[:limit]] for passage in passages]
            model = self._model
            async with self._resident.lease.use_async(self._local_device):     # a generation waits for it
                if hasattr(model, "predict"):
                    scores = await asyncio.to_thread(model.predict, pairs)
                else:
                    scores = await asyncio.to_thread(model.compute_score, pairs)
        return [float(score) for score in (scores if hasattr(scores, "__iter__") else [scores])]

    async def _ollama_scores(self, query: str, passages: list[str]) -> list[float] | None:
        model = self._status.model
        if self._residency is not None and not await self._residency.fits_alongside(model):
            logger.info("Reranker %s skipped: it would evict the loaded model", model)
            return None
        options = {"temperature": 0, "num_predict": 2}
        if self._residency is not None:
            options.update(await self._residency.resident_options(model))
        scores = []
        for passage in passages:
            reply = await self._client.chat(model, [{"role": "user", "content": OLLAMA_RERANK_PROMPT.format(
                query=query[:QUERY_CHARS], document=passage[:MAX_PASSAGE_CHARS])}], think=False, options=options)
            answer = str((reply or {}).get("content") or "").strip().lower()
            scores.append(1.0 if answer.startswith(("yes", "sì", "si", "oui", "ja", "sí")) else 0.0)
        return scores

    async def _llama_scores(self, query: str, passages: list[str]) -> list[float]:
        """
        One /v1/rerank call to the reranker's llama-server (started now when it is not running): the passages cut to
        fit one slot, only the first ones that fit knowledge.reranker_budget_s at the speed measured so far.
        """
        from engine.knowledge.reranker_server import RerankerServer, passage_limit
        gguf = self._status.path
        if self._server is None or self._server.gguf != gguf:
            if self._server is not None:
                await self._server.shutdown()
            self._server = (self._server_factory or RerankerServer)(gguf, self._llama, getattr(self._client, "gpu", None))
        query = query[:QUERY_CHARS]
        cap = LLAMACPP_CPU_PASSAGE_CHARS if self._llama.on_cpu else MAX_PASSAGE_CHARS
        limit = passage_limit(self._llama.context, query, cap)
        passages = [passage[:limit] for passage in passages]
        budget = float(getattr(self._llama, "budget_s", 0) or 0)
        timeout = self._llama.request_limit_s       # a request's limit, and the wait for the server's start
        affordable = getattr(self._server, "affordable", None)
        count = affordable(query, passages, budget, timeout) if affordable else len(passages)
        if count == 0:                              # the CPU is too busy now: the fused order, no request
            return []
        return await self._server.rerank(query, passages[:count], timeout)

    @property
    def server_running(self) -> bool:
        """The reranker's llama-server CarlEgid started is alive now (no probe: Settings > Models and engines)."""
        return bool(self._server is not None and self._server.running)

    async def release(self) -> int:
        """Settings > release: the llama-server stopped unless a search uses it (the next search starts it again)."""
        return await self._server.release() if self._server is not None else 0

    async def llama_server(self) -> bool | None:
        """Whether llama.cpp's llama-server is on this computer (the install guide); None when not wired here."""
        if self._llama is None:
            return None
        try:
            return bool(await asyncio.to_thread(self._llama.binary))
        except Exception:
            return False

    async def shutdown(self) -> None:
        """Stops the reranker's llama-server (with the engine)."""
        if self._server is not None:
            await self._server.shutdown()

    def _warn_once(self, text: str) -> None:
        if text not in self._warned:
            self._warned.add(text)
            logger.warning(text)

    def _limit(self, status: RerankerStatus) -> int:
        limit = self.max_candidates
        if status.backend == LOCAL and self._local_device != "cuda":
            limit = min(limit, CPU_MAX_CANDIDATES)
        if status.backend == LLAMACPP and status.device == "cpu":
            limit = min(limit, LLAMACPP_CPU_MAX_CANDIDATES)
        return limit

    async def rerank(self, query: str, candidates: list[tuple[str, str]]) -> list[str] | None:
        """
        candidates: (id, text) in fused order. Returns the ids reordered (candidates beyond the limit keep their
        place after the reranked ones), or None when no reranker is usable now. Never raises.
        """
        if self.mode == "off" or len(candidates) < 2:
            return None
        status = await self.status()
        if status.backend == LLAMACPP:
            from engine.knowledge.reranker_server import RerankNotReady, RerankTimeout
            head = candidates[:self._limit(status)]
            try:
                scores = await self._llama_scores(query, [text for _, text in head])
                return self._reordered(candidates, scores, len(scores))   # the budget may have taken fewer
            except RerankNotReady as exc:             # its llama-server still starting: the fused order this time
                logger.info("Reranking with llama-server skipped (fused order kept): %s", exc)
                return None
            except RerankTimeout as exc:              # a loaded CPU: the fused order now, fewer candidates next time
                self._warn_once(f"Reranking with llama-server too slow now (fused order kept): {exc}")
                return None
            except Exception as exc:                  # left out for a while: the next backend, else the fused order
                self._warn_once(f"Reranking with llama-server failed (left out for {FAILURE_COOLDOWN_S} s, the next "
                                f"reranker or the fused order is used): {exc}")
                self._failed[LLAMACPP] = time.monotonic() + FAILURE_COOLDOWN_S
                await self.shutdown()
                status = await self.status(refresh=True)
        if not status.available:
            return None
        limit = self._limit(status)
        head = candidates[:limit]
        try:
            if status.backend == LOCAL:
                scores = await self._local_scores(query, [text for _, text in head])
            else:
                scores = await self._ollama_scores(query, [text for _, text in head])
        except Exception as exc:
            logger.warning("Reranking failed (fused order kept): %s", exc)
            if status.backend == LOCAL:
                self._status = RerankerStatus(reason=f"failed to load: {exc}")
                self._checked_at = time.monotonic()
            return None
        return self._reordered(candidates, scores, limit)

    @staticmethod
    def _reordered(candidates: list[tuple[str, str]], scores: list[float] | None, limit: int) -> list[str] | None:
        head, tail = candidates[:limit], candidates[limit:]
        if not scores or len(scores) != len(head):
            return None
        # Stable: equal scores keep the fused order (the yes/no backend relies on it)
        order = sorted(range(len(head)), key=lambda i: (-scores[i], i))
        return [head[i][0] for i in order] + [cid for cid, _ in tail]


# --------------------------------------------------------------------------- #
# Guided install (Documents panel and "To do for you")
# --------------------------------------------------------------------------- #

RERANKER_MODEL_SUGGESTED = "ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF"   # multilingual (Italian, English, code)
RERANKER_MODEL_FILE = "qwen3-reranker-0.6b-q8_0.gguf"
RERANKER_MODEL_FOLDER = "Qwen3-Reranker-0.6B"
RERANKER_MODEL_MB = 640                   # the Q8_0 GGUF of Qwen3-Reranker-0.6B
RERANKER_RUN_MB = 1300                    # its llama-server on the CPU: weights + 4096-token context + buffers (measured)
RERANKER_LICENSE = "Apache-2.0"
LIBRARY_MODEL = "BAAI/bge-reranker-v2-m3"  # the local library route (sentence-transformers), about 1100 MB


def install_guide(ram_free_mb: int | None = None, vram_free_mb: int | None = None, models_dir: str | None = None,
                  llama_server: bool | None = None) -> dict:
    """
    How to add a reranker and what it costs here: CarlEgid never downloads it, the user does. The suggested one is a
    GGUF for llama.cpp's llama-server, on the CPU by default (knowledge.reranker_gpu_layers puts it on the GPU);
    llama_server False = this computer has no llama-server yet (said in the explanation).
    """
    where = []
    if ram_free_mb is not None:
        where.append(f"CPU (the default): {ram_free_mb} MB of RAM free, about {RERANKER_RUN_MB} MB needed while it "
                     f"runs; each rerank is capped by knowledge.reranker_budget_s.")
    if vram_free_mb is not None:
        where.append(f"GPU (only with knowledge.reranker_gpu_layers): {vram_free_mb} MB free now, "
                     f"{RERANKER_MODEL_MB} MB needed next to the chat model"
                     + (" (fits)." if vram_free_mb >= RERANKER_MODEL_MB + 300 else " (it would stay on the CPU)."))
    if llama_server is False:
        where.append("It runs on llama.cpp's llama-server, not found here: Settings > Models > llama.cpp names the "
                     "build for this computer.")
    folder = f"{(models_dir or '~/models').rstrip('/')}/{RERANKER_MODEL_FOLDER}"
    return {
        "model": RERANKER_MODEL_SUGGESTED,
        "file": RERANKER_MODEL_FILE,
        "memory_mb": RERANKER_MODEL_MB,
        "license": RERANKER_LICENSE,
        "backend": LLAMACPP,
        "steps": [f"huggingface-cli download {RERANKER_MODEL_SUGGESTED} {RERANKER_MODEL_FILE} --local-dir {folder}"],
        "alternative": {"backend": LOCAL, "model": LIBRARY_MODEL,
                        "steps": ["pip install sentence-transformers", f"huggingface-cli download {LIBRARY_MODEL}"]},
        "explanation": ("A cross-encoder reads the question and each excerpt together and reorders the top candidates: "
                        "better answers on long or similar documents. " + " ".join(where)).strip(),
    }
