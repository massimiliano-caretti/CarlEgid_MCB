"""
Asynchronous HTTP client for Ollama (local LLM server).

It exposes only what the engine needs:
  - list and details of the models (capabilities: vision, tools, thinking)
  - streaming chat with support for tools and images
  - non-streaming chat (for titles, descriptions, delegations)
  - unloading of the models from the GPU (to free VRAM before ComfyUI)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from engine.core.i18n import msg
from engine.core.temporary_scope import keeps_nothing
from engine.llm.backends import embedding_prompts
from engine.llm.backends.call_metering import metered_call, metered_stream
from engine.llm.backends.call_observers import observe_final
from engine.llm.backends.ps_sizes import whole_sizes
from engine.llm.backends.embed_guard import EmbedGuard, _is_embedding_name, own_server_holds_gpu
from engine.llm.backends.interruptions import ModelTimeoutError, OllamaError
from engine.llm.backends.ollama_call_options import _capped_context, _format_argument, held_options
from engine.llm.backends.think_tags import ThinkSplitter, closed, learn, split_chunk, split_message
from engine.llm.residency import warm_state
from engine.llm.residency.embedding_cache import EmbeddingCache
from engine.llm.residency.gpu_coordinator import GpuCoordinator, shared_use
from engine.llm.residency.prefill_cache import PrefillTracker
from engine.llm.residency.warm_state import CallRecord, WarmTracker
from engine.llm.backends.schema_subset import OLLAMA, provider_tools

logger = logging.getLogger(__name__)

# A model with less than this share of its size in VRAM is split between GPU and CPU (as residency.SPLIT_THRESHOLD)
SPLIT_SHARE = 0.97


class ContextOverflowError(OllamaError):
    """
    A request NOT sent because its prompt does not fit the model's largest context (engine/llm/context/call_context.py):
    Ollama would have silently dropped its beginning. `text` is the message for the user (localizable).
    """

    def __init__(self, model: str, prompt_tokens: int, maximum: int):
        self.model, self.prompt_tokens, self.maximum = model, int(prompt_tokens), int(maximum)
        self.text = msg("Prompt is too long: about {tokens} tokens, while {model} holds at most {limit} tokens "
                        "(with room for the answer). Nothing was sent. Shorten the message or the attachment, use "
                        "/compact or start a new chat, or choose a model with a larger context.",
                        tokens=self.prompt_tokens, model=model, limit=self.maximum)
        super().__init__(self.text)


# Diagnostics: with CARLEGID_DUMP_PROMPTS=<folder> the last prompts sent to the models are saved
DUMP_DIR = os.environ.get("CARLEGID_DUMP_PROMPTS")
DUMP_KEEP = 20
# Seconds an /api/ps answer is reused (several components ask for it in the same moment, every agent step)
PS_CACHE_SECONDS = 2.0


def dump_prompt(payload: dict[str, Any]) -> None:
    if not DUMP_DIR or keeps_nothing():             # a temporary chat's prompt is never dumped
        return
    (folder := Path(DUMP_DIR)).mkdir(parents=True, exist_ok=True)
    (folder / f"{time.time():.3f}_{payload['model'].replace(':', '_')}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    for old in sorted(folder.glob("*.json"))[:-DUMP_KEEP]:
        old.unlink(missing_ok=True)


class OllamaClient:
    def __init__(self, base_url: str, timeout_s: float = 900, keep_alive: str = "10m"):
        self._base_url = base_url.rstrip("/")
        self.served_by: dict[str, str] = {}     # model -> the backend of its last finished call ("" = Ollama)
        # Requests to the models share the GPU; ComfyUI generations take it exclusively
        self.gpu = GpuCoordinator()
        self._timeout = httpx.Timeout(timeout_s, connect=10)
        self._keep_alive = keep_alive
        # Context each model was loaded with: reusing it prevents Ollama from reloading
        # the model when secondary calls (titles, summaries, memories) do not specify it
        self._loaded_context: dict[str, int] = {}
        # Optional backend for some models (engine/llm/backends/llamacpp/); None = everything on Ollama
        self.dispatch = None
        # Further optional backends (e.g. the directional steering one, engine/llm/activation_steering), asked before `dispatch`
        self.backends: list = []
        # Query embeddings shared within a turn (the same user text is embedded once)
        self.embedding_cache = EmbeddingCache()
        self.embed_guard = EmbedGuard()
        # One pooled HTTP client (keep-alive connections), bound to the event loop that created it
        self._http: httpx.AsyncClient | None = None
        self._http_loop: asyncio.AbstractEventLoop | None = None
        # Last /api/ps answer: (monotonic time, models)
        self._ps_cache: tuple[float, list[dict[str, Any]]] | None = None
        # Which chat each model's KV cache holds (the memory clock of the chat bar, engine/llm/residency/warm_state.py)
        self.warm = WarmTracker()
        # Largest context of each model (native context length, from the model registry's /api/show) and the guard
        # that caps num_ctx at it and refuses a prompt that cannot fit (ollama.context_overflow_guard)
        self._max_context: dict[str, int] = {}
        self.context_guard = True
        # How many prompt tokens each call really read (the rest came from Ollama's prompt cache): prefill_cache.py
        self.prefill = PrefillTracker()
        # Where the embedding model runs (performance.embedding_device): "gpu" = Ollama decides (as before), "cpu" =
        # always on the CPU, "auto" = on the CPU while the VRAM is tight (see _embed_options). embed_fits: "would the
        # embedding model fit beside the loaded models without evicting them" (residency.fits_alongside)
        self.embedding_device = "gpu"
        # agent.tool_schema_subset (set by the container): the Ollama JSON Schema subset step of the tools
        self.schema_subset = True
        self.embed_fits = None
        # Async (model, options) run before a chat / generate call goes to Ollama: frees VRAM CarlEgid's own servers
        # hold when the load needs it (engine/llm/residency/backend_yield.py). None = nothing (as before)
        self.before_load = None
        self.local_show = None                  # model -> /api/show-like dict of a llamacpp.local_models GGUF, or None
        # The owner's chat template copies (engine/llm/catalogue/ollama_template_copies.py): a request asks for the copy
        # of a model while its template is active, /api/ps names it as its base. None = every model as it is
        self.template_copies = None
        # One context per loaded model (engine/llm/context/context_hold.py): the planner's decision per model, and
        # name -> need floor (set by the container with performance.one_context_per_model; None = off, as before)
        self.planned_context: dict[str, int] = {}
        self.context_floor = None

    def note_model_context(self, model: str, tokens: int | None) -> None:
        """The model's largest context (None / 0 = unknown: no cap for it)."""
        if model and tokens and int(tokens) > 0:
            self._max_context[model] = int(tokens)
        elif model:
            self._max_context.pop(model, None)

    def _wire(self, model: str) -> str:
        """The name Ollama is asked for: the model, or its chat template copy while that template is active."""
        return model if self.template_copies is None else self.template_copies.wire(model)

    def max_context(self, model: str) -> int | None:
        """The model's largest context, when known and the guard is on (None = no cap)."""
        return self._max_context.get(model) if self.context_guard else None

    # ------------------------------------------------------------------ #
    # Pooled HTTP client
    # ------------------------------------------------------------------ #

    def _client(self) -> httpx.AsyncClient:
        """The shared client of the running event loop (a new loop, e.g. in tests or scripts, gets its own)."""
        loop = asyncio.get_running_loop()
        if self._http is None or self._http.is_closed or self._http_loop is not loop:
            self._http = httpx.AsyncClient(timeout=self._timeout)
            self._http_loop = loop
        return self._http

    async def aclose(self) -> None:
        """Closes the pooled connections (engine shutdown)."""
        http, self._http, self._http_loop = self._http, None, None
        if http is not None and not http.is_closed:
            await http.aclose()

    def add_backend(self, backend) -> None:
        """Registers an optional backend (handles / chat_stream / chat / Unavailable, like `dispatch`)."""
        if backend not in self.backends:
            self.backends.append(backend)

    def _backends_for(self, model: str, messages: list[dict]) -> list:
        """The optional backends that want this call, in order (empty = Ollama, the normal path)."""
        return [b for b in (*self.backends, self.dispatch) if b is not None and b.handles(model, messages)]

    def _note_request(self, model: str, messages: list[dict] | None, tools, options: dict,
                      estimated: int | None = None) -> CallRecord:
        """
        A request goes to Ollama: its cache now holds this prompt (warm_state; estimated for main steps only).
        estimated: the prompt estimate the caller already made (None = computed here when needed).
        """
        prompt = 0
        if warm_state.is_main_call():
            if estimated is None:
                from engine.llm.context import call_context
                estimated = call_context.estimated_prompt_tokens(messages or [], tools)
            prompt = estimated
        return self.warm.started(model, prompt_tokens=prompt, window=int(options.get("num_ctx") or 0))

    def _note_model_used(self, model: str) -> None:
        """A request for a model that /api/ps did not list loads it (and may evict another): the cache is stale."""
        cached = self._ps_cache
        if cached and not any(model in (m.get("name"), m.get("model")) for m in cached[1]):
            self._ps_cache = None

    # ------------------------------------------------------------------ #
    # Information on the models
    # ------------------------------------------------------------------ #

    async def is_available(self) -> bool:
        try:
            return (await self._client().get(f"{self._base_url}/api/version", timeout=5)).status_code == 200
        except httpx.HTTPError:
            return False

    async def list_models(self) -> list[dict[str, Any]]:
        response = await self._client().get(f"{self._base_url}/api/tags", timeout=30)
        response.raise_for_status()
        return response.json().get("models", [])

    async def show_model(self, model: str) -> dict[str, Any]:
        if self.local_show is not None and (shown := self.local_show(model)) is not None:
            return shown                       # a local GGUF that Ollama does not have (llamacpp/local_serving.py)
        response = await self._client().post(f"{self._base_url}/api/show", json={"model": model}, timeout=60)
        if response.status_code != 200:
            raise OllamaError(response.text)
        return response.json()

    async def loaded_models(self, max_age: float = PS_CACHE_SECONDS) -> list[dict[str, Any]]:
        """
        Models loaded by Ollama (/api/ps "models": name, size, size_vram, context_length, expires_at...).
        The answer is reused for `max_age` seconds (0 = always ask); it is dropped when CarlEgid unloads a model
        or sends a request to a model that was not loaded. Errors are raised (nothing is cached).
        """
        cached = self._ps_cache
        if cached and max_age > 0 and time.monotonic() - cached[0] < max_age:
            return [dict(m) for m in cached[1]]
        response = await self._client().get(f"{self._base_url}/api/ps", timeout=10)
        response.raise_for_status()
        models = await whole_sizes(self, response.json().get("models", []) or [])   # under-reported MoE (ps_sizes)
        if self.template_copies is not None:
            models = self.template_copies.as_base(models)
        self._ps_cache = (time.monotonic(), models)
        return [dict(m) for m in models]

    async def list_running(self) -> list[dict[str, Any]]:
        """Same as loaded_models() (kept for the existing callers)."""
        return await self.loaded_models()

    # ------------------------------------------------------------------ #
    # GPU memory management
    # ------------------------------------------------------------------ #

    async def unload_model(self, model: str) -> None:
        """Asks Ollama to free the memory of the model at once (Ollama answers at once and frees it afterwards: tens
        of seconds for a large model). Embedding models refuse generate: they get embed keep_alive 0 instead."""
        self._ps_cache = None
        self.warm.forget_model(model)
        self.prefill.forget(model)
        for backend in self._backends_for(model, []):    # a model of llama-server (Inkling): Ollama does not have it
            unload = getattr(backend, "unload", None)
            if unload is not None and await unload(model):
                return
        try:
            answer = await self._client().post(f"{self._base_url}/api/generate",
                                               json={"model": self._wire(model), "keep_alive": 0}, timeout=60)
            if answer.status_code >= 400:
                await self._client().post(f"{self._base_url}/api/embed", json={"model": model, "input": "", "keep_alive": 0},
                                          timeout=60)
        finally:
            self._ps_cache = None

    async def unload_all(self) -> list[str]:
        """Unloads all the models currently in memory. Returns the names unloaded."""
        unloaded = []
        for running in await self.loaded_models(max_age=0):
            name = running.get("name") or running.get("model")
            await self.unload_model(name)
            unloaded.append(name)
        if unloaded:
            logger.info("Ollama models unloaded from the GPU: %s", ", ".join(unloaded))
        return unloaded

    # ------------------------------------------------------------------ #
    # Embeddings (long-term memory)
    # ------------------------------------------------------------------ #

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        texts = embedding_prompts.as_documents(model, texts)    # EmbeddingGemma's prompts; other models: the same list
        known = self.embedding_cache.partial(model, texts)         # None per text not cached (P2-3)
        if known is not None and None not in known:
            return known
        all_texts, texts = texts, [text for text, vector in zip(texts, known) if vector is None] if known else texts
        if self.embed_guard.paused(texts):
            raise OllamaError("embeddings paused after a timeout: the text search answers meanwhile")
        self._note_model_used(model)
        payload = {"model": model, "input": texts, "keep_alive": self._keep_alive}
        options = await self._embed_options(model)
        if options:
            payload["options"] = options
        flight = self.embedding_cache.begin(model, texts)           # I219-13: identical requests in flight, counted
        try:
            async with shared_use(self.gpu, "ollama", model):
                if url := (getattr(self, "embedding_servers", None) or {}).get(model):   # memory.embedding_server
                    vectors = await embedding_prompts.server_embed(self._client(), url, texts)
                else:
                    self.warm.used(model)       # CarlEgid's own model now: never waited for as another program's
                    response = await self.embed_guard.post(self._client(), f"{self._base_url}/api/embed", payload,
                                                           texts)
                    if response.status_code != 200:
                        raise OllamaError(response.text)
                    vectors = response.json().get("embeddings", [])
        finally:
            self.embedding_cache.end(flight)
        self.embedding_cache.store(model, texts, vectors)
        if known is not None and len(texts) < len(all_texts):        # the cached ones in their places
            fresh = iter(vectors)
            vectors = [vector if vector is not None else next(fresh) for vector in known]
        return vectors

    async def _embed_options(self, model: str) -> dict:
        """
        {"num_gpu": 0} when the embedding model should run on the CPU, {} to let Ollama place it (as before).
        auto: the VRAM is tight when a loaded chat model is already split between GPU and CPU, or when the embedding
        model is not loaded and would not fit beside the loaded models (it would evict or split the chat model), or
        while CarlEgid's own llama-server holds or takes the GPU (embed_guard.own_server_holds_gpu). An embedding model
        already running on the CPU stays there while a chat model is loaded (moving it would reload it and take the
        VRAM back). A query embedding on the CPU takes a fraction of a second.
        """
        device = str(self.embedding_device or "gpu").lower()
        if device == "cpu":
            return {"num_gpu": 0}
        if device != "auto":
            return {}
        if own_server_holds_gpu((*self.backends, self.dispatch)):
            logger.debug("Embedding model %s runs on the CPU: CarlEgid's llama-server holds the GPU", model)
            return {"num_gpu": 0}
        try:
            loaded = await self.loaded_models()
        except Exception:                              # Ollama busy: let it decide, as before
            return {}
        names = (model, f"{model}:latest")
        own = next((m for m in loaded if m.get("name") in names or m.get("model") in names), None)
        chats = [m for m in loaded if m is not own and not _is_embedding_name(str(m.get("name") or m.get("model") or ""))]
        tight = any(0 < int(m.get("size_vram") or 0) < SPLIT_SHARE * int(m.get("size") or 0) for m in chats)
        if not tight and own is not None:
            tight = bool(chats) and not int(own.get("size_vram") or 0)
        if not tight and own is None and chats and self.embed_fits is not None:
            try:
                tight = not await self.embed_fits(model)
            except Exception:
                tight = False
        if tight:
            logger.debug("Embedding model %s runs on the CPU: the VRAM is tight", model)
        return {"num_gpu": 0} if tight else {}

    # ------------------------------------------------------------------ #
    # Chat
    # ------------------------------------------------------------------ #

    async def _before_load(self, model: str, options: dict | None) -> None:
        hook = self.before_load
        if hook is not None:
            try:
                await hook(model, options)
            except Exception as exc:                   # a help: never a reason to fail the call
                logger.debug("before_load hook failed for %s: %s", model, exc)

    async def _loaded_ctx(self, model: str) -> int | None:
        """Context the model is loaded with: the one this client loaded it with, else /api/ps (None = not loaded)."""
        if model in self._loaded_context:
            return self._loaded_context[model]
        try:
            running = await self.loaded_models()
        except Exception:                              # Ollama busy / unreachable: the call decides without it
            return None
        for entry in running:
            if model in (entry.get("name"), entry.get("model")) and entry.get("context_length"):
                return int(entry["context_length"])
        return None

    async def context_for(self, model: str, options: dict | None = None) -> int | None:
        """
        The context a call to `model` with these options will run with when it needs no more than that: the
        num_ctx the caller sets, else the context the model is loaded with. None = not loaded (the call gets a
        context that holds it). Callers that can shorten their input clip it to this (engine/llm/context/call_context.py).
        """
        explicit = int((options or {}).get("num_ctx") or 0)
        return explicit or await self._loaded_ctx(model)

    async def _fit_options(self, model: str, messages: list[dict], tools, think, options: dict | None,
                           estimated: int | None = None) -> dict:
        """
        Options whose num_ctx holds the prompt and the reply (see engine/llm/context/call_context.py), never above the
        model's largest context. Raises ContextOverflowError, before anything is sent, when even that cannot hold
        the prompt and the smallest answer. estimated: call_context.estimated_prompt_tokens of the request, when the
        caller has it (the estimate walks every message and serialises the tools: done once per call).
        """
        from engine.llm.context import call_context
        from engine.llm.context.context_builder import scaled_tokens

        options = dict(options or {})
        if estimated is None:
            estimated = call_context.estimated_prompt_tokens(messages, tools)
        prompt = scaled_tokens(estimated, model)
        reply = call_context.reply_tokens(options, think)
        maximum = self.max_context(model)
        if call_context.overflows(prompt, maximum):
            logger.warning("Request to %s not sent: ~%d prompt tokens do not fit its largest context (%d) with room "
                           "for an answer (Ollama would cut the start of the prompt)", model, prompt, maximum)
            raise ContextOverflowError(model, prompt, maximum)
        explicit = int(options.get("num_ctx") or 0) or None
        loaded = None if explicit else await self._loaded_ctx(model)
        wanted = call_context.fitted_context(prompt, reply, explicit=explicit, loaded=loaded)
        num_ctx = call_context.fitted_context(prompt, reply, explicit=explicit, loaded=loaded, maximum=maximum)
        if (explicit or loaded) and num_ctx > (explicit or loaded):
            logger.info("Context of %s raised from %d to %d for a call of ~%d prompt + %d reply tokens (it would "
                        "be truncated)", model, explicit or loaded, num_ctx, prompt, reply)
        if num_ctx < wanted:
            logger.info("Context of %s capped at its maximum %d (%d wanted for ~%d prompt + %d reply tokens)",
                        model, num_ctx, wanted, prompt, reply)
        if num_ctx < wanted and prompt + reply > num_ctx:
            # Capped at the model's maximum: the answer gets the room left, never more (no shift in mid-answer)
            room = call_context.answer_room(prompt, num_ctx)
            predict = int(options.get("num_predict") or 0)
            if predict <= 0 or predict > room:
                options["num_predict"] = room
        options["num_ctx"] = num_ctx
        return options

    @staticmethod
    def _estimate(messages: list[dict], tools) -> int:
        """The prompt estimate of a request (call_context.estimated_prompt_tokens), made once per call."""
        from engine.llm.context import call_context
        return call_context.estimated_prompt_tokens(messages or [], tools)

    def _chat_payload(self, model, messages, tools, think, options, stream, format=None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._wire(model),
            "messages": closed(model, messages, tools, think, format),     # no reasoning written (think_tags)
            "stream": stream,
            "keep_alive": self._keep_alive,
        }
        if tools:
            # Keywords Ollama would drop written into the descriptions (engine/llm/backends/schema_subset.py);
            # the same list when there are none
            payload["tools"] = provider_tools(tools, OLLAMA, self.schema_subset)
        if format is not None:
            payload["format"] = format                 # structured output: "json" or a JSON schema
        if think is not None:
            payload["think"] = think
        options = dict(options or {})
        if "num_ctx" in options:
            self._loaded_context[model] = options["num_ctx"]
        elif model in self._loaded_context:
            options["num_ctx"] = self._loaded_context[model]
        if options:
            payload["options"] = options
        return payload

    @metered_stream                                    # the live metrics (call_metering.py)
    async def chat_stream(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        think: bool | None = None,
        options: dict | None = None,
        *,
        format: dict | str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yields the fragments of the answer as they arrive (native Ollama format). format: "json" or a JSON schema."""
        limit = None                                   # largest num_ctx Ollama can serve, when a backend says so
        for dispatch in self._backends_for(model, messages):
            try:
                async for chunk in dispatch.chat_stream(model, messages, tools, think, options,
                                                        **_format_argument(dispatch.chat_stream, format)):
                    if chunk.get("done"):                  # the same observers as Ollama's path (P1-7)
                        observe_final(self, model, messages, tools, chunk, options=options)
                        self.served_by[model] = type(dispatch).__module__.rsplit(".", 2)[-2]   # I219-8: who served
                    yield chunk
                return
            except dispatch.Unavailable as exc:        # the backend logged why: the call goes to Ollama
                limit = getattr(exc, "max_context", None) or limit
        estimated = self._estimate(messages, tools)
        options = await held_options(self, model, await self._fit_options(model, messages, tools, think, options, estimated))
        options = _capped_context(options, limit)
        payload = self._chat_payload(model, messages, tools, think, options, stream=True, format=format)
        await self._before_load(model, payload.get("options"))
        dump_prompt(payload)
        self._note_model_used(model)
        record = self._note_request(model, messages, tools, payload.get("options") or {}, estimated)
        signature = self.prefill.signature(messages, tools, (payload.get("options") or {}).get("num_ctx"))
        splitter = ThinkSplitter(model, think)         # "<think>" written in the answer (think_tags.py; learnt too)
        try:
            async with shared_use(self.gpu, "ollama", model):
                async with self._client().stream("POST", f"{self._base_url}/api/chat", json=payload, timeout=self._timeout) as response:
                    if response.status_code != 200:
                        body = (await response.aread()).decode(errors="replace")
                        raise OllamaError(f"Ollama {response.status_code}: {body}")
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        chunk = json.loads(line)
                        if "error" in chunk:
                            raise OllamaError(chunk["error"])
                        if chunk.get("done"):
                            observe_final(self, model, messages, tools, chunk, estimated, record, signature)
                            self.served_by[model] = ""        # Ollama served it (after a fallback too)
                        yield split_chunk(splitter, chunk)
        except httpx.ReadTimeout as exc:
            raise self.timeout_error() from exc

    async def generate(self, model: str, prompt: str, *, suffix: str | None = None, options: dict | None = None,
                       timeout_s: float | None = None) -> dict[str, Any]:
        """
        Non-streaming /api/generate (fill-in-the-middle when `suffix` is given: the model template must support it,
        Ollama lists such models with the "insert" capability). Same context bookkeeping as the chat calls.
        """
        options = await held_options(self, model, dict(options or {}))
        if "num_ctx" in options:
            self._loaded_context[model] = options["num_ctx"]
        elif model in self._loaded_context:
            options["num_ctx"] = self._loaded_context[model]
        payload: dict[str, Any] = {"model": self._wire(model), "prompt": prompt, "stream": False,
                                   "keep_alive": self._keep_alive,
                                   **({"suffix": suffix} if suffix is not None else {})}
        if options:
            payload["options"] = options
        await self._before_load(model, options)
        self._note_model_used(model)
        self._note_request(model, None, None, options)
        self.prefill.forget(model)                     # another prompt in the model's cache slot
        timeout = httpx.Timeout(timeout_s, connect=5) if timeout_s else self._timeout
        try:
            async with shared_use(self.gpu, "ollama", model):              # like chat: no load inside a ComfyUI exclusive section (review 2026-10-29)
                response = await self._client().post(f"{self._base_url}/api/generate", json=payload, timeout=timeout)
        except httpx.ReadTimeout as exc:
            raise self.timeout_error(timeout.read) from exc
        if response.status_code != 200:
            raise OllamaError(f"Ollama {response.status_code}: {response.text}")
        return response.json()

    def timeout_error(self, seconds: float | None = None) -> OllamaError:
        """Clear message for a request that got no data within the read timeout (seconds: the one used, default the client's)."""
        used = self._timeout.read if seconds is None else seconds
        return ModelTimeoutError(msg("Ollama did not answer within {seconds} s; other programs may be using the GPU "
                                     "(or the model is too big for the free memory)", seconds=int(used or 0)))

    async def chat_usage(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        think: bool | None = None,
        options: dict | None = None,
        *,
        format: dict | str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """
        Complete answer like chat(), plus the usage of the call: (message, final fields) where the final fields
        are those of the last chunk (prompt_eval_count, eval_count, durations, done_reason). Streamed under the
        hood, so it goes through the same backends as chat_stream.
        """
        content, thinking, calls, final = [], [], [], {}
        extra = {"format": format} if format is not None else {}
        async for chunk in self.chat_stream(model, messages, tools=tools, think=think, options=options, **extra):
            message = chunk.get("message") or {}
            content.append(message.get("content") or "")
            thinking.append(message.get("thinking") or "")
            calls += message.get("tool_calls") or []
            if chunk.get("done"):
                final = chunk
        reply: dict[str, Any] = {"role": "assistant", "content": "".join(content)}
        if any(thinking):
            reply["thinking"] = "".join(thinking)
        if calls:
            reply["tool_calls"] = calls
        usage = {key: value for key, value in final.items() if key not in ("message", "model", "created_at", "done")}
        return reply, usage

    @metered_call
    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None, think: bool | None = None,
                   options: dict | None = None, *, format: dict | str | None = None) -> dict[str, Any]:
        """Complete answer in a single call. Returns the `message` field. format: "json" or a JSON schema."""
        limit = None                                   # largest num_ctx Ollama can serve, when a backend says so
        for dispatch in self._backends_for(model, messages):
            try:
                reply = await dispatch.chat(model, messages, tools, think, options,
                                            **_format_argument(dispatch.chat, format))
                self.served_by[model] = type(dispatch).__module__.rsplit(".", 2)[-2]   # the metrics' engine (I219-8)
                return reply
            except dispatch.Unavailable as exc:        # the backend logged why: the call goes to Ollama
                limit = getattr(exc, "max_context", None) or limit
        estimated = self._estimate(messages, tools)
        options = await held_options(self, model, await self._fit_options(model, messages, tools, think, options, estimated))
        options = _capped_context(options, limit)
        payload = self._chat_payload(model, messages, tools, think, options, stream=False, format=format)
        await self._before_load(model, payload.get("options"))
        dump_prompt(payload)
        self._note_model_used(model)
        record = self._note_request(model, messages, tools, payload.get("options") or {}, estimated)
        signature = self.prefill.signature(messages, tools, (payload.get("options") or {}).get("num_ctx"))
        async with shared_use(self.gpu, "ollama", model):
            try:
                response = await self._client().post(f"{self._base_url}/api/chat", json=payload, timeout=self._timeout)
            except httpx.ReadTimeout as exc:
                raise self.timeout_error() from exc
            if response.status_code != 200:
                raise OllamaError(f"Ollama {response.status_code}: {response.text}")
            body = response.json()
            observe_final(self, model, messages, tools, body, estimated, record, signature)
            self.served_by[model] = ""            # Ollama served it: a call that is not streamed named no engine
            learn(model, think, (body.get("message") or {}).get("content", ""))
            return split_message(body.get("message", {}))
