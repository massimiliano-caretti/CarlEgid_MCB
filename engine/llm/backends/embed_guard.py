"""
The time a request for embeddings may wait. A turn's few short texts are answered in a fraction of a second, 5 s with
the model to load. A stuck request cost three waits of 120 s in one turn (live 2026-10-30: 4 min before the first
word, with Ollama idle), so short texts get less time, and after a timeout the next short requests fail at once for a
minute: each lookup falls back on its text search instead of waiting too. Long batches (indexing) keep their 120 s.

The cause of that stall (journal 2026-10-30, /api/embed logged only at its end: 499, 23m15s): bge-m3 was asked of the
GPU with 1.2 GiB free, too little for Ollama, which queued it to evict lfm2.5:8b. That model served on, each use
renewed its keep_alive, and whatever else needed a load waited in Ollama's one scheduler queue until the model expired
5 minutes after its last use. A client's timeout does not reach that queue. residency.fits_alongside now keeps Ollama's
headroom, so such a request runs on the CPU; the warning below names the case if another request ends up there.
"""

from __future__ import annotations

import logging
import time

import httpx

logger = logging.getLogger(__name__)

QUERY_TIMEOUT_S = 20.0
QUERY_TEXTS = 8
BATCH_TIMEOUT_S = 120.0
PAUSE_S = 60.0
EMBEDDING_NAME_HINTS = ("embed", "bge", "minilm", "e5-")


def _is_embedding_name(name: str) -> bool:
    return any(hint in name.lower() for hint in EMBEDDING_NAME_HINTS)


def own_server_holds_gpu(backends) -> bool:
    """
    A backend of CarlEgid's own (llama-server, holds_gpu) holds the GPU or is starting on it: an embedding model on
    "auto" then runs on the CPU. Ollama does not see that server: found live (2026-11-25), bge-m3 loaded on the GPU
    beside a 27B that llama-server split, and took the VRAM the 27B's first prompt needed.
    """
    for backend in backends:
        holds = getattr(backend, "holds_gpu", None)
        try:
            if callable(holds) and holds():
                return True
        except Exception:                              # a help for the decision: never its failure
            continue
    return False


class EmbedGuard:
    def __init__(self):
        self.paused_until = 0.0

    @staticmethod
    def _short(texts: list[str]) -> bool:
        return len(texts) <= QUERY_TEXTS

    def paused(self, texts: list[str]) -> bool:
        return self._short(texts) and time.monotonic() < self.paused_until

    async def post(self, client: httpx.AsyncClient, url: str, payload: dict, texts: list[str]) -> httpx.Response:
        short = self._short(texts)
        try:
            return await client.post(url, json=payload, timeout=QUERY_TIMEOUT_S if short else BATCH_TIMEOUT_S)
        except httpx.TimeoutException:
            if short:
                self.paused_until = time.monotonic() + PAUSE_S
            logger.warning("Embedding request timed out (%d texts, %s, options %s): with nothing in Ollama's log it is "
                           "queued behind an eviction until the loaded model's keep_alive ends", len(texts),
                           payload.get("model"), payload.get("options"))
            raise
