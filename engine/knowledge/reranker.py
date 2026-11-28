"""
Reranking of the fused candidates of a document search with a small cross-encoder (bge-reranker family).

A cross-encoder reads the question and each excerpt TOGETHER, so it judges relevance much better than the
embedding distance; it is too slow for the whole index, so it only reorders the top 20-30 fused candidates.

Backends, detected and never downloaded:
  local    sentence-transformers (CrossEncoder) or FlagEmbedding (FlagReranker) installed in the engine's Python,
           with a reranker model ALREADY on disk: `knowledge.reranker_model` (name or folder) or a bge-reranker /
           cross-encoder found in the Hugging Face cache. It runs on the GPU only when the free VRAM is enough,
           otherwise on the CPU (fewer candidates, shorter excerpts) so it never pushes the main model out.
  ollama   an installed Ollama model with "rerank" in its name (e.g. a Qwen3-Reranker build), asked "yes"/"no"
           per excerpt; used only when it fits next to the loaded models (engine/llm/residency/residency.py).
  none     the fused order stays (search() is unchanged).

Setting `knowledge.reranker`: auto (use one when available) | off.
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

LOCAL, OLLAMA = "local", "ollama"
MAX_PASSAGE_CHARS = 1600
CPU_MAX_CANDIDATES = 16
CPU_MAX_PASSAGE_CHARS = 900
GPU_HEADROOM_MB = 600
DETECT_TTL_S = 300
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

    @property
    def available(self) -> bool:
        return self.backend is not None

    def to_dict(self) -> dict:
        return {"available": self.available, "backend": self.backend, "model": self.model, "device": self.device,
                "reason": self.reason}


def _hf_cache_dirs() -> list[Path]:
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
        if any((root / cache_name).is_dir() for root in _hf_cache_dirs()):
            return configured
        return None
    found: list[str] = []
    for root in _hf_cache_dirs():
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
                 gpu_probe=None, max_candidates: int = 24):
        self.mode = mode if mode in ("auto", "off") else "auto"
        self.configured_model = configured_model or ""
        self.max_candidates = max(2, int(max_candidates))
        self._client = client
        self._residency = residency
        self._gpu_probe = gpu_probe
        self._status: RerankerStatus | None = None
        self._checked_at = 0.0
        self._model = None                      # loaded local model
        self._local_device = ""                 # where it was loaded (cpu | cuda)
        self._load_lock = asyncio.Lock()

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

    async def status(self, refresh: bool = False) -> RerankerStatus:
        if self.mode == "off":
            return RerankerStatus(reason="off")
        if self._status is not None and not refresh and time.monotonic() - self._checked_at < DETECT_TTL_S:
            return self._status
        status = RerankerStatus(reason="no reranker model installed")
        library = local_library()
        model = await asyncio.to_thread(find_local_reranker, self.configured_model) if library else None
        if library and model:
            status = RerankerStatus(LOCAL, model, "", f"{library}")
        else:
            ollama_model = await self._ollama_reranker()
            if ollama_model:
                status = RerankerStatus(OLLAMA, ollama_model, "ollama", "")
            elif not library:
                status.reason = "sentence-transformers not installed and no reranker in Ollama"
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
        return "cuda" if gpu.available and gpu.free_mb >= need + GPU_HEADROOM_MB else "cpu"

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
        async with self._load_lock:
            if self._model is None:
                self._local_device = await self._device()
                self._model = await asyncio.to_thread(self._load_local, self._status.model, self._local_device)
            self._status.device = self._local_device
        cpu = self._local_device == "cpu"
        limit = CPU_MAX_PASSAGE_CHARS if cpu else MAX_PASSAGE_CHARS
        pairs = [[query, passage[:limit]] for passage in passages]
        model = self._model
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
                query=query[:600], document=passage[:MAX_PASSAGE_CHARS])}], think=False, options=options)
            answer = str((reply or {}).get("content") or "").strip().lower()
            scores.append(1.0 if answer.startswith(("yes", "sì", "si", "oui", "ja", "sí")) else 0.0)
        return scores

    async def rerank(self, query: str, candidates: list[tuple[str, str]]) -> list[str] | None:
        """
        candidates: (id, text) in fused order. Returns the ids reordered (candidates beyond the limit keep their
        place after the reranked ones), or None when no reranker is usable now. Never raises.
        """
        if self.mode == "off" or len(candidates) < 2:
            return None
        status = await self.status()
        if not status.available:
            return None
        limit = self.max_candidates
        if status.backend == LOCAL and self._local_device != "cuda":
            limit = min(limit, CPU_MAX_CANDIDATES)
        head, tail = candidates[:limit], candidates[limit:]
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
        if not scores or len(scores) != len(head):
            return None
        # Stable: equal scores keep the fused order (the yes/no backend relies on it)
        order = sorted(range(len(head)), key=lambda i: (-scores[i], i))
        return [head[i][0] for i in order] + [cid for cid, _ in tail]


# --------------------------------------------------------------------------- #
# Guided install (Documents panel and "To do for you")
# --------------------------------------------------------------------------- #

RERANKER_MODEL_SUGGESTED = "BAAI/bge-reranker-v2-m3"
RERANKER_MODEL_MB = 1100                  # weights of bge-reranker-v2-m3 (base, multilingual); the large one ~2200 MB


def install_guide(ram_free_mb: int | None = None, vram_free_mb: int | None = None) -> dict:
    """
    How to add a reranker and what it costs here: CarlEgid never downloads it, the user does. The model runs on the
    GPU only when it fits next to the loaded models, otherwise on the CPU (slower, fewer candidates).
    """
    where = []
    if vram_free_mb is not None:
        where.append(f"GPU: {vram_free_mb} MB free now, {RERANKER_MODEL_MB} MB needed next to the chat model"
                     + (" (fits)" if vram_free_mb >= RERANKER_MODEL_MB + 300 else " (it would run on the CPU)"))
    if ram_free_mb is not None:
        where.append(f"CPU: {ram_free_mb} MB of RAM free, {RERANKER_MODEL_MB} MB needed, about 1-2 s per question")
    return {
        "model": RERANKER_MODEL_SUGGESTED,
        "memory_mb": RERANKER_MODEL_MB,
        "steps": [
            "pip install sentence-transformers",
            f"huggingface-cli download {RERANKER_MODEL_SUGGESTED}",
        ],
        "explanation": ("A cross-encoder reads the question and each excerpt together and reorders the top candidates: "
                        "better answers on long or similar documents. " + " ".join(where)).strip(),
    }
