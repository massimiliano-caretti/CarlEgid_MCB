"""
The time a request for embeddings may wait. A turn's few short texts are answered in a fraction of a second, 5 s with
the model to load. A stuck request cost three waits of 120 s in one turn (measured 2026-10-30: 4 min before the first
word, with Ollama idle), so short texts get less time, and after a timeout the next short requests fail at once for a
minute: each lookup falls back on its text search instead of waiting too. Long batches (indexing) keep their 120 s.

The cause of that stall (journal 2026-10-30, /api/embed logged only at its end: 499, 23m15s): bge-m3 was asked of the
GPU with 1.2 GiB free, too little for Ollama, which queued it to evict lfm2.5:8b. That model served on, each use
renewed its keep_alive, and whatever else needed a load waited in Ollama's one scheduler queue until the model expired
5 minutes after its last use. A client's timeout does not reach that queue. residency.fits_alongside now keeps Ollama's
headroom, so such a request runs on the CPU; the warning below names the case if another request ends up there.

A turn embeds its request before its chat model is loaded. With a chat model on its way that leaves no room beside it
(coming_needs_the_room), the embedding model goes on the CPU at once: on the GPU it was thrown out seconds later and
loaded again at the next turn (measured 2026-12-28: 13 s each time).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time

import httpx

from engine.llm.residency.gpu_coordinator import shared_use

logger = logging.getLogger(__name__)

QUERY_TIMEOUT_S = 20.0
QUERY_TEXTS = 8
CODING_WAIT_S = 1.5           # agent.coding_embed_wait_cap: the most a coding turn waits before its first step
BATCH_TIMEOUT_S = 120.0
PAUSE_S = 60.0
EMBEDDING_NAME_HINTS = ("embed", "bge", "minilm", "e5-")
MAX_THREADS = 8               # threads_for: more only wait for each other on a processor that others use too
# A model with less than this share of its size in VRAM is split between GPU and CPU (as residency.SPLIT_THRESHOLD)
SPLIT_SHARE = 0.97


def threads_for(setting: int, logical: int | None = None) -> int:
    """
    performance.embedding_threads as the num_thread sent to Ollama, 0 = not sent. Always the same number for every call:
    Ollama loads the model again when it changes.
    """
    if setting:
        return max(0, setting)
    return max(1, min(MAX_THREADS, (logical or os.cpu_count() or 2) // 2))


def _outcome_read(task: asyncio.Task) -> None:
    """The end of a request nobody waits for any more: its error is logged, never "exception was never retrieved"."""
    if not task.cancelled() and task.exception() is not None:
        logger.info("Embedding the turn went on without: %s", task.exception())


def _is_embedding_name(name: str) -> bool:
    return any(hint in name.lower() for hint in EMBEDDING_NAME_HINTS)


def own_server_holds_gpu(backends) -> bool:
    """
    A backend of CarlEgid's own (llama-server, holds_gpu) holds the GPU or is starting on it: an embedding model on
    "auto" then runs on the CPU. Ollama does not see that server: measured 2026-11-25, bge-m3 loaded on the GPU beside a
    27B that llama-server split, and took the VRAM the 27B's first prompt needed.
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
        self.behind = None              # the request a coding turn stopped waiting for (agent.coding_embed_wait_cap)
        self._placing: dict[str, asyncio.Future] = {}      # model -> the options of its first unanswered request

    @staticmethod
    def _short(texts: list[str]) -> bool:
        return len(texts) <= QUERY_TEXTS

    def paused(self, texts: list[str]) -> bool:
        if self.behind is not None and self.behind.done():
            self.behind = None
        return self._short(texts) and (self.behind is not None or time.monotonic() < self.paused_until)

    @contextlib.asynccontextmanager
    async def placed(self, client, model: str):
        """
        The options of a request for embeddings. While one is unanswered the others take its options: until Ollama has
        loaded the model /api/ps does not list it and its VRAM is already taken, so a second request decided for the
        CPU and the model was loaded twice in a row (2026-12-31: 16 s, then again).
        """
        first = self._placing.get(model)
        if first is not None and first.get_loop() is asyncio.get_running_loop():
            options = await asyncio.shield(first)
            if options is not None:
                yield dict(options)
                return
        mine = self._placing[model] = asyncio.get_running_loop().create_future()
        try:
            options = await client._embed_options(model)
            mine.set_result(options)
            yield dict(options)
        finally:
            if not mine.done():
                mine.set_result(None)                      # not decided: whoever waits decides by itself
            if self._placing.get(model) is mine:
                del self._placing[model]
                client._note_model_used(model)             # the next one is decided on what is loaded now

    async def wait_at_most(self, request, seconds: float) -> bool:
        """
        Runs the coroutine `request` and waits `seconds` for it: True = answered. After that it goes on by itself (the
        embedding model finishes loading, its vectors reach the cache) and short requests fail at once until it ends,
        so the turn's lookups use their text search instead of queueing behind the same load.
        """
        task = asyncio.ensure_future(request)
        try:
            done, _ = await asyncio.wait({task}, timeout=seconds)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if done:
            task.result()
            return True
        self.behind = task
        task.add_done_callback(_outcome_read)
        return False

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


async def coming_needs_the_room(client, model: str, loaded: list[dict]) -> bool:
    """The model of the chat turn running now is not loaded yet, and it cannot stay on the GPU with `model`."""
    residency = getattr(client, "residency", None)
    if residency is None:
        return False
    from engine.llm.residency.residency import WHOLE_MARGIN_MB
    try:
        coming = residency.latest_chat_model()
        if not coming or not residency.chat_turn_running(coming) \
                or any(coming in (m.get("name"), m.get("model")) for m in loaded):
            return False
        return await residency.can_coexist([coming, model], WHOLE_MARGIN_MB) is False    # None = not known: as before
    except Exception as exc:                           # a help for the decision: never its failure
        logger.debug("Room for the chat model on its way not read: %s", exc)
        return False


async def load_ahead(client, model: str) -> bool:
    """Loads the embedding model where embed_options puts it, embedding nothing (Ollama loads the model of an empty
    input). True when a load was asked; False: loaded already, served elsewhere, or paused after a timeout."""
    if not model or model in (getattr(client, "embedding_servers", None) or {}) or client.embed_guard.paused([""]):
        return False
    loaded = await client.loaded_models(max_age=0)
    if any(name in (model, f"{model}:latest") for m in loaded for name in (m.get("name"), m.get("model"))):
        return False
    payload = {"model": model, "input": "", "keep_alive": client._keep_alive}
    async with client.embed_guard.placed(client, model) as options, shared_use(client.gpu, "ollama", model):
        if options:
            payload["options"] = options
        client.warm.used(model)
        response = await client._client().post(f"{client._base_url}/api/embed", json=payload, timeout=BATCH_TIMEOUT_S)
    client._ps_cache = None                            # it is in memory now
    return response.status_code == 200


async def embed_options(client, model: str) -> dict:
    """
    {"num_gpu": 0} when the embedding model should run on the CPU, {} to let Ollama place it (as before), for the
    OllamaClient `client`. auto: the VRAM is tight when a loaded chat model is already split between GPU and CPU, or
    when the embedding model is not loaded and would not fit beside the loaded models (it would evict or split the chat
    model), or while CarlEgid's own llama-server holds or takes the GPU (own_server_holds_gpu) - unless
    engines.small_model_coexistence measured that it fits beside that server (client.small_model_beside,
    engine/llm/residency/coexistence.py). An embedding model already running on the CPU stays there while a chat
    model is loaded (moving it would reload it and take the VRAM back). A query embedding on the CPU takes a fraction
    of a second.
    """
    device = str(client.embedding_device or "gpu").lower()
    if device == "cpu":
        return {"num_gpu": 0}
    if device != "auto":
        return {}
    if own_server_holds_gpu((*client.backends, client.dispatch)):
        beside = getattr(client, "small_model_beside", None)
        if beside is not None and await beside(model):
            return {}
        logger.debug("Embedding model %s runs on the CPU: CarlEgid's llama-server holds the GPU", model)
        return {"num_gpu": 0}
    try:
        loaded = await client.loaded_models()
    except Exception:                              # Ollama busy: let it decide, as before
        return {}
    names = (model, f"{model}:latest")
    own = next((m for m in loaded if m.get("name") in names or m.get("model") in names), None)
    chats = [m for m in loaded if m is not own and not _is_embedding_name(str(m.get("name") or m.get("model") or ""))]
    tight = any(0 < int(m.get("size_vram") or 0) < SPLIT_SHARE * int(m.get("size") or 0) for m in chats)
    if not tight and (own is None or not int(own.get("size_vram") or 0)):
        tight = await coming_needs_the_room(client, model, loaded)
    if not tight and own is not None:
        tight = bool(chats) and not int(own.get("size_vram") or 0)
    if not tight and own is None and chats and client.embed_fits is not None:
        try:
            tight = not await client.embed_fits(model)
        except Exception:
            tight = False
    if tight:
        logger.debug("Embedding model %s runs on the CPU: the VRAM is tight", model)
    return {"num_gpu": 0} if tight else {}
