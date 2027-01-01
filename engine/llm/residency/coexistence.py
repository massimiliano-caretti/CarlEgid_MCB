"""
Small models on the GPU beside CarlEgid's own llama-server, when they measurably fit (RT-7,
engines.small_model_coexistence, OFF by default; off = this module is never imported).

Off, while CarlEgid's llama-server holds the GPU the embedding model runs on the CPU (embed_guard.embed_options: found
live, bge-m3 on the GPU took the VRAM a 27B's first prompt needed) and the reranker's llama-server runs on the CPU
unless knowledge.reranker_gpu_layers says otherwise. On, each may run on the GPU when every number is measured and
fits, and the chat model keeps the first claim on the card:

  room      the running server has answered a request (its compute buffers are allocated: the free VRAM is what
            stays free), it is not starting, and nvidia-smi (or the card's own report) gives the free VRAM now
  embedding its size as Ollama last reported it loaded in this run (/api/ps "size": weights, KV cache and buffers);
            a model never seen loaded stays on the CPU, one loaded already stays where it is (a move reloads it)
  reranker  its GGUF's size + the KV cache of its slots (the GGUF header's layout; an unknown architecture: CPU) +
            the compute buffers (context_plan.compute_buffer_mb)
  fits      free VRAM - need >= the llama-server's own reserve (llamacpp.vram_reserve_mb, else max(1 GB, 8%))

They give way (give_way) before a llama-server start plans its VRAM (CarlEgid's own embedding models leave the GPU,
the reranker placed on it stops) and before a model loads on Ollama (the reranker stops: Ollama does not see its
VRAM; Ollama evicts an idle embedding model itself). The next request of each decides again. Any missing number, an
error, a starting server: the CPU, as before.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

MB = 1 << 20
LLAMA_SERVER = "llama-server"            # the live metrics' engine name of CarlEgid's llama-server
_GIVE_WAY: list[Callable[[], Awaitable[Any]]] = []      # stops of the small servers placed on the GPU now
_SEEN_MB: dict[str, float] = {}                          # embedding model -> its size as Ollama reported it loaded


# --------------------------------------------------------------------------- #
# The rule (pure)
# --------------------------------------------------------------------------- #

def fits(free_mb: float, need_mb: float, reserve_mb: float) -> bool:
    return free_mb > 0 and need_mb > 0 and free_mb - need_mb >= reserve_mb


def served_once(server: Any) -> bool:
    """The server answered a request since its start (its buffers are allocated: the free VRAM is what stays)."""
    from engine.llm.backends.llamacpp.slot_keep import ended
    from engine.llm.speeds import inference_metrics

    started = float(getattr(server, "started_at", 0) or 0)
    return any(record.get("engine") == LLAMA_SERVER and record.get("status") == "ok" and ended(record) >= started
               for record in inference_metrics.metrics().records)


async def room_beside(backend: Any) -> tuple[float, float] | None:
    """(free MB, reserve MB) beside CarlEgid's running llama-server; None when the card must not be shared now."""
    server = getattr(backend, "_server", None)
    if server is None or getattr(backend, "_starting", False) or not server.alive or not served_once(server):
        return None
    gpu = await backend._gpu()
    if not getattr(gpu, "available", False) or not getattr(gpu, "free_mb", 0):
        return None
    return float(gpu.free_mb), float(backend._reserve_mb(int(getattr(gpu, "total_mb", 0) or 0)))


# --------------------------------------------------------------------------- #
# The embedding model (OllamaClient.small_model_beside)
# --------------------------------------------------------------------------- #

def _entry(loaded: list[dict], model: str) -> dict | None:
    names = (model, f"{model}:latest")
    return next((m for m in loaded if m.get("name") in names or m.get("model") in names), None)


async def embedding_beside(backend: Any, ollama: Any, model: str) -> bool:
    """True when the embedding model may load on the GPU beside the running llama-server (module docstring)."""
    try:
        entry = _entry(await ollama.loaded_models(), model)
        if entry is not None:
            _SEEN_MB[model] = int(entry.get("size") or 0) / MB
            return bool(int(entry.get("size_vram") or 0))    # loaded already: it stays where it is
        need = _SEEN_MB.get(model, 0.0)
        room = await room_beside(backend) if need else None
        if room is None:
            return False
        placed = fits(room[0], need, room[1])
    except Exception as exc:                                  # a help for the decision: the CPU, as before
        logger.debug("Embedding model %s beside llama-server not decided: %s", model, exc)
        return False
    logger.info("Embedding model %s %s the GPU beside llama-server: %.0f MB needed, %.0f MB free, %.0f MB reserve",
                model, "loads on" if placed else "stays off", need, room[0], room[1])
    return placed


# --------------------------------------------------------------------------- #
# The reranker's llama-server (LlamaRerankConfig.placer)
# --------------------------------------------------------------------------- #

def reranker_need_mb(gguf: str, tokens: int) -> float | None:
    """Its weights + the KV cache of `tokens` + compute buffers, MB (None: the header cannot tell its KV cache)."""
    from engine.llm.backends.llamacpp.gguf_header import read_header
    from engine.llm.context.context_plan import compute_buffer_mb
    from engine.llm.context.kv_cache import kv_layout

    try:
        layout = kv_layout(read_header(gguf)["model_info"], "f16")
        size = os.path.getsize(gguf)
    except (OSError, ValueError) as exc:
        logger.debug("Reranker %s not measured: %s", gguf, exc)
        return None
    if not layout.known:
        return None
    return (size + layout.bytes_for(tokens)) / MB + compute_buffer_mb(tokens)


async def reranker_beside(backend: Any, gguf: str, tokens: int, stop: Callable[[], Awaitable[Any]]) -> bool:
    """True when the reranker's server may start with every layer on the GPU; then `stop` gives way when asked."""
    import asyncio

    try:
        room = await room_beside(backend)
        need = await asyncio.to_thread(reranker_need_mb, gguf, tokens) if room is not None else None
    except Exception as exc:
        logger.debug("Reranker beside llama-server not decided: %s", exc)
        return False
    if room is None or need is None:
        return False
    placed = fits(room[0], need, room[1])
    logger.info("Reranker %s the GPU beside llama-server: %.0f MB needed, %.0f MB free, %.0f MB reserve",
                "starts on" if placed else "stays off", need, room[0], room[1])
    if placed:
        _GIVE_WAY.append(stop)
    return placed


def forget(stop: Callable[[], Awaitable[Any]]) -> None:
    """A placed server stopped by itself (idle, released): nothing to stop for it any more."""
    while stop in _GIVE_WAY:
        _GIVE_WAY.remove(stop)


def placed() -> bool:
    return bool(_GIVE_WAY)


# --------------------------------------------------------------------------- #
# Giving way to a chat model
# --------------------------------------------------------------------------- #

async def stop_placed() -> int:
    """Stops every small server placed on the GPU; how many."""
    stops = list(_GIVE_WAY)
    _GIVE_WAY.clear()
    for stop in stops:
        try:
            await stop()
        except Exception as exc:
            logger.warning("A small model beside llama-server did not stop: %s", exc)
    return len(stops)


async def give_way(backend: Any) -> None:
    """A llama-server start plans its VRAM: CarlEgid's own embedding models leave the GPU, a placed reranker stops."""
    from engine.llm.backends.embed_guard import _is_embedding_name

    stopped = await stop_placed()
    try:
        names = [entry.get("name") or entry.get("model") for entry in await backend._own_ollama_on_gpu()
                 if _is_embedding_name(str(entry.get("name") or entry.get("model") or ""))]
        if names:
            await backend._unload_ollama_models(names)
    except Exception as exc:
        logger.warning("Embedding models not moved off the GPU before the start: %s", exc)
        names = []
    if stopped or names:
        logger.info("Before the llama-server start: %d small server(s) stopped, %s left the GPU", stopped,
                    ", ".join(names) or "no embedding model")


async def before_ollama_load(ollama: Any, model: str) -> None:
    """A chat / generate call to Ollama: when its model is not loaded, the placed reranker stops (Ollama does not see
    its VRAM and would split the model)."""
    if not _GIVE_WAY:
        return
    try:
        if _entry(await ollama.loaded_models(), model) is not None:
            return
    except Exception:
        pass
    await stop_placed()


def reset() -> None:
    """Tests."""
    _GIVE_WAY.clear()
    _SEEN_MB.clear()
