"""
The OpenAI-compatible backend (remote_models, off by default): the user's own endpoint as a MAIN model of a chat.

It plugs into the model client like the other optional backends (OllamaClient.add_backend: handles / chat_stream /
chat / Unavailable) and into the model registry (an extra source of ModelInfo, source "remote", provider
"openai_compatible"), so a remote model is chosen, listed and called like a local one:

  - names "<model>@<endpoint>" only (endpoints.py); every other model stays on Ollama;
  - chat completions with streaming (SSE), tool calls in the OpenAI format mapped to CarlEgid's (wire.py), the token
    counts from `usage`, the HTTP failures and rate limits as RemoteModelError (errors.py: one wait for a short
    Retry-After through http_client.retry_safe, else the error says when to try again);
  - the context window from the endpoint's model list or remote_models.endpoints.<name>.context_window; a prompt
    that cannot fit is refused before anything is sent (ContextOverflowError, as on Ollama);
  - the address and the API key from the secret store (`credentials`, injected by the app), plain http only to
    this computer or a private address, timeouts through make_client("online");
  - no GPU: the calls never take the GPU coordinator; the residency policy and the memory planner count the model
    as remote (no VRAM, nothing to evict, no prompt cache to protect);
  - before EVERY request the `gate` (engine/agents/loop/remote_gate.py, injected by the app) applies the
    confidential-chat policy and the network-user rule; a refusal raises before anything is sent.
A failure never falls back to a local model: the user chose this one (Unavailable is never raised).

UNS-27: an endpoint whose `provider` is "anthropic" speaks Anthropic's Messages API (anthropic_wire.py: x-api-key,
POST /messages, its SSE events, its paginated model list with context windows and output caps); the panel's
connections (providers.py) are owner-only endpoints with a fixed address, read again live (reload) when the panel
switches one on or off.

C1a: a model server on this computer, colibrì, vLLM or Strata (local_server.py, an endpoint with local_gpu): a
loopback address only, its health read before its model list (a server that is down lists nothing), its requests under
the GPU coordinator's shared use, and no confidential-chat dialog (nothing leaves the computer). Its models have the
"thinking" capability and its requests carry the turn's reasoning choice (`think`, and the turn's effort read through
the `effort` callable injected by the app: wire.reasoning_fields); the other endpoints get no reasoning field.

PC-2.1: the `watch` injected by the app (engine/agents/strategy/cloud_step/outbound.py) sees every request that leaves
the computer, after the gate and the size check: the coding turn's cloud step masks its requests there, checks its
daily budget (a refusal raises before anything is sent), then counts and prices the provider's reported usage. Its
fields join the final chunk (cloud_cost...), and every final chunk of a request that left the computer says
"remote": True (the Live metrics page marks those calls). Any other request goes through unchanged.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx

from engine.core.i18n import msg
from engine.core.platform.http_client import make_client, retry_after_s, retry_safe
from engine.core.platform.network import credential_url_problem
from engine.core.service_views import ModelAccess
from engine.llm.backends.openai_compatible import anthropic_wire as anthropic
from engine.llm.backends.openai_compatible import errors, local_server
from engine.llm.backends.openai_compatible.endpoints import (ANTHROPIC, PROVIDER, REMOTE_SOURCE, Endpoint, endpoints,
                                                             model_name, split_name)
from engine.llm.backends.openai_compatible.wire import (StreamMapper, answer_message, listed_models, normalised_chunk,
                                                        request_payload, usage_fields)

logger = logging.getLogger(__name__)

RATE_LIMIT_ATTEMPTS = 2                   # one more try after a 429 ...
RATE_LIMIT_WAIT_S = 20.0                  # ... when its Retry-After is at most this
LIST_TIMEOUT_S = 15.0
LIST_PAGES = 5                            # Anthropic's model list: at most this many pages of 1000

Credentials = Callable[[str], tuple[str, str]]          # endpoint name -> (base_url, api_key); "" = not stored
Gate = Callable[[str, str], Awaitable[None]]            # (model, destination) -> raises when it may not be sent
Effort = Callable[[], str]                              # the running turn's effort ("" outside a turn)
# watch: outgoing(model, messages, tools, options) -> (messages, ticket | None); finished(ticket, final) -> dict;
# failed(ticket, error): the requests that leave the computer (see the module docstring)


class _NeverRaised(Exception):
    """OllamaClient falls back to Ollama on backend.Unavailable: a remote model has no local copy."""


class OpenAICompatibleBackend:
    Unavailable = _NeverRaised

    def __init__(self, section: Any, ollama: Any = None, *, default_context: int = 16384,
                 credentials: Credentials | None = None, gate: Gate | None = None, effort: Effort | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, watch: Any = None):
        self._ollama = ollama
        self.default_context = int(default_context or 16384)
        self._credentials = credentials or (lambda name: ("", ""))
        self.gate = gate
        self.effort = effort                                # the turn's effort, for a server's reasoning level
        self.watch = watch                                  # the requests that leave the computer (PC-2.1)
        self._transport = transport                         # tests: a fake server
        self._endpoints: dict[str, Endpoint] = endpoints(section)
        self._listed: dict[str, list[tuple[str, int | None]]] = {}
        self._caps: dict[str, dict[str, int]] = {}          # endpoint -> model -> listed output cap (Anthropic)
        self._thinking = anthropic.ThinkingBlocks()         # the provider's signed thinking of each tool step
        self.errors: dict[str, str] = {}                    # endpoint -> why its model list was not read
        self.reachable: dict[str, bool] = {}                # local_gpu endpoint -> its GET /health answered

    def reload(self, section: Any) -> None:
        """The endpoints read again (the panel switched a connection on or off); the lists of the others are kept."""
        self._endpoints = endpoints(section)
        for name in set(self._listed) - set(self._endpoints):
            self._listed.pop(name, None)
            self._caps.pop(name, None)
            self.errors.pop(name, None)
            self.reachable.pop(name, None)

    # ------------------------------------------------------------------ names and rules
    @property
    def endpoints(self) -> dict[str, Endpoint]:
        return dict(self._endpoints)

    def _resolve(self, model: str) -> tuple[Endpoint, str] | None:
        parts = split_name(model)
        if parts is None or parts[1] not in self._endpoints:
            return None
        return self._endpoints[parts[1]], parts[0]

    def handles(self, model: str, messages: list[dict] | None = None) -> bool:
        """Cheap synchronous check used by OllamaClient: only "<model>@<configured endpoint>"."""
        return self._resolve(model) is not None

    is_remote = handles

    def routable(self, model: str) -> bool:
        """The automatic router may pick it (remote_models.endpoints.<name>.router)."""
        found = self._resolve(model)
        return bool(found and found[0].router)

    def network_allowed(self, model: str) -> bool:
        found = self._resolve(model)
        return bool(found and found[0].network_users)

    def owner_only(self, model: str) -> bool:
        """A connection of the panel (providers.py): the owner's turns only."""
        found = self._resolve(model)
        return bool(found and found[0].owner_only)

    def uses_local_gpu(self, model: str) -> bool:
        """A server on this computer holding its own GPU / RAM (local_server.py): nothing leaves the computer."""
        found = self._resolve(model)
        return bool(found and found[0].local_gpu)

    stays_local = uses_local_gpu

    def _secrets(self, entry: Endpoint) -> tuple[str, str]:
        try:
            base_url, key = self._credentials(entry.name)
        except Exception as exc:                            # an unreadable secret: as not stored
            logger.warning("Secret of remote endpoint %s not read: %s", entry.name, exc)
            base_url, key = "", ""
        if entry.owner_only or entry.local_gpu:             # a panel connection, a local server: its address is fixed
            base_url = entry.base_url
        if entry.local_gpu:
            key = local_server.env_key(entry) or key        # remote_models.<name>.api_key_env first
        return (str(base_url or entry.base_url or "").strip().rstrip("/"), str(key or "").strip())

    def base_url(self, endpoint: str) -> str:
        entry = self._endpoints.get(endpoint)
        return self._secrets(entry)[0] if entry else ""

    def destination(self, model: str) -> str:
        """What a dialog names: "<remote model>, <address>"."""
        found = self._resolve(model)
        return f"{found[1]}, {self._secrets(found[0])[0] or found[0].name}" if found else model

    def _target(self, model: str) -> tuple[Endpoint, str, str, str]:
        found = self._resolve(model)
        if found is None:
            raise errors.from_status(model, model, 404, "")
        entry, remote = found
        base_url, key = self._secrets(entry)
        if not base_url:
            raise errors.not_configured(entry.name)
        if entry.owner_only and not key:                    # a panel connection never calls without its key
            raise errors.no_key(entry.name)
        problem = local_server.loopback_problem(base_url) if entry.local_gpu else credential_url_problem(base_url)
        if problem:
            raise errors.refused_url(entry.name, problem)
        return entry, remote, base_url, key

    def _client(self, entry: Endpoint, key: str, timeout_s: float | None = None) -> httpx.AsyncClient:
        if entry.provider == ANTHROPIC:
            options: dict[str, Any] = {"headers": anthropic.headers(key)}
        else:
            options = {"headers": {"Authorization": f"Bearer {key}"} if key else {}}
        if self._transport is not None:
            options["transport"] = self._transport
        seconds = float(timeout_s or entry.timeout_s or 120)
        return make_client("online", timeout=httpx.Timeout(seconds, connect=10.0), **options)

    # ------------------------------------------------------------------ model list
    def context_window(self, entry: Endpoint, listed: int | None) -> int:
        return int(listed or entry.context_window or self.default_context)

    def offered(self, entry: Endpoint) -> list[tuple[str, int | None]]:
        """(remote id, listed context) of the endpoint's models: the configured ones, else its own list."""
        listed = dict(self._listed.get(entry.name, []))
        if entry.models:
            return [(model, listed.get(model)) for model in entry.models]
        return list(listed.items())

    def model_infos(self) -> list:
        """ModelInfo entries for the model registry (an extra source); the client learns their context windows."""
        from engine.llm.catalogue.model_registry import ModelInfo

        infos = []
        for entry in self._endpoints.values():
            capabilities = ((["tools"] if entry.tools else []) + (["vision"] if entry.vision else [])
                            + (["thinking"] if entry.reasoning else []))     # a local server takes `think`
            for remote, listed in self.offered(entry):
                name, context = model_name(remote, entry.name), self.context_window(entry, listed)
                infos.append(ModelInfo(name=name, source=REMOTE_SOURCE, provider=PROVIDER, stays_local=entry.local_gpu,
                                       capabilities=list(capabilities), context_length=context))
                note = getattr(self._ollama, "note_model_context", None)
                if note is not None:
                    note(name, context)                     # the client refuses a prompt that cannot fit
        return infos

    async def list_remote(self, entry: Endpoint) -> list[tuple[str, int | None]]:
        """GET <base_url>/models of one endpoint (raises RemoteModelError); Anthropic's pages and output caps."""
        _, _, base_url, key = self._target(model_name("-", entry.name))
        found: list[tuple[str, int | None]] = []
        caps: dict[str, int] = {}
        after = ""
        async with self._client(entry, key, LIST_TIMEOUT_S) as client:
            for _ in range(LIST_PAGES if entry.provider == ANTHROPIC else 1):
                query = (f"?limit=1000{'&after_id=' + after if after else ''}" if entry.provider == ANTHROPIC else "")
                body = await self._get_json(client, entry, f"{base_url}/models{query}")
                if entry.provider != ANTHROPIC:
                    return listed_models(body)
                for model, context, cap in anthropic.listed_models(body):
                    found.append((model, context))
                    if cap:
                        caps[model] = cap
                after = str(body.get("last_id") or "") if isinstance(body, dict) and body.get("has_more") else ""
                if not after:
                    break
        self._caps[entry.name] = caps
        return found

    async def _get_json(self, client: httpx.AsyncClient, entry: Endpoint, url: str) -> Any:
        try:
            response = await retry_safe(lambda: client.get(url), method="GET", attempts=2)
        except httpx.TimeoutException as exc:
            raise errors.timed_out(entry.name) from exc
        except httpx.HTTPError as exc:
            raise errors.unreachable(entry.name, exc) from exc
        if response.status_code != 200:
            raise errors.from_status(entry.name, "-", response.status_code, response.text, retry_after_s(response))
        try:
            return response.json()
        except ValueError as exc:
            raise errors.from_status(entry.name, "-", 502, f"not a model list: {exc}") from exc

    async def refresh(self) -> None:
        """The model lists of the endpoints that offer theirs (a refresh hook of the model registry). Never raises."""
        for entry in self._endpoints.values():
            if not entry.list_models:
                continue
            if entry.local_gpu and not await self.check_health(entry):
                continue                                    # not running: nothing listed, one log line per change
            try:
                self._listed[entry.name] = await self.list_remote(entry)
                self.errors.pop(entry.name, None)
            except errors.RemoteModelError as exc:
                self.errors[entry.name] = str(exc.text)
                logger.warning("Model list of remote endpoint %s not read: %s", entry.name, exc.text)

    async def check_health(self, entry: Endpoint) -> bool:
        """A local_gpu endpoint (local_server.py): GET /health with a short timeout. Down: its list emptied, its error
        set, logged only when the state changes. Never raises."""
        try:
            _, _, base_url, key = self._target(model_name("-", entry.name))
        except errors.RemoteModelError as exc:
            up, reason = False, str(exc.text)
        else:
            async with self._client(entry, key, local_server.HEALTH_TIMEOUT_S) as client:
                up = await local_server.healthy(client, base_url)
            server = local_server.server_of(entry.name)
            reason = msg("{name} is not running at {url} (start it with `{command}`).", name=server.label,
                         url=base_url, command=server.start_command)
        if up != self.reachable.get(entry.name):
            log = logger.info if up or entry.name not in self.reachable else logger.warning
            log("Local server %s %s", entry.name, "answers" if up else f"does not answer: {reason}")
        self.reachable[entry.name] = up
        if not up:
            self._listed[entry.name] = []
            self.errors[entry.name] = str(reason)
        return up

    async def probe(self, name: str) -> dict[str, Any]:
        """For the doctor: {"ok", "models", "ms", "error"} of one endpoint (its list is read again)."""
        entry = self._endpoints[name]
        started = time.monotonic()
        if entry.local_gpu and not await self.check_health(entry):
            return {"ok": False, "models": 0, "ms": int((time.monotonic() - started) * 1000),
                    "error": self.errors.get(name, ""), "kind": errors.UNREACHABLE}
        try:
            listed = await self.list_remote(entry)
        except errors.RemoteModelError as exc:
            return {"ok": False, "models": 0, "ms": int((time.monotonic() - started) * 1000), "error": exc.text,
                    "kind": exc.kind}
        self._listed[name] = listed
        return {"ok": True, "models": len(self.offered(entry)), "ms": int((time.monotonic() - started) * 1000),
                "error": ""}

    # ------------------------------------------------------------------ chat
    def _turn_effort(self) -> str:
        """The running turn's effort (the injected callable; "" without one or when it fails)."""
        try:
            return str(self.effort() or "") if self.effort is not None else ""
        except Exception as exc:                            # never blocks a request: the default level
            logger.debug("Turn effort not read: %s", exc)
            return ""

    async def _prepared(self, model: str, messages: list[dict], tools, options: dict | None, *, stream: bool,
                        format, think: bool | None = None) -> tuple[Endpoint, str, str, dict, Any]:
        """(endpoint, key, url, payload, the watch's ticket or None); raises before anything is sent."""
        entry, remote, base_url, key = self._target(model)
        if self.gate is not None:
            await self.gate(model, self.destination(model))    # raises: nothing is sent
        self._check_fits(model, entry, remote, messages, tools)
        ticket = None
        if self.watch is not None and not entry.local_gpu:  # raises (budget): nothing is sent
            messages, ticket = await self.watch.outgoing(model, messages, tools, options)
        if entry.provider == ANTHROPIC:
            payload = anthropic.request_payload(remote, messages, tools if entry.tools else None, options,
                                                stream=stream, format=format, vision=entry.vision,
                                                output_cap=self._caps.get(entry.name, {}).get(remote),
                                                thinking=self._thinking)
            return entry, key, f"{base_url}/messages", payload, ticket
        payload = request_payload(remote, messages, tools if entry.tools else None, options, stream=stream,
                                  format=format, vision=entry.vision, think=think, reasoning=entry.reasoning,
                                  effort=self._turn_effort() if think and entry.reasoning else None)
        return entry, key, f"{base_url}/chat/completions", payload, ticket

    def _check_fits(self, model: str, entry: Endpoint, remote: str, messages: list[dict], tools) -> None:
        from engine.llm.backends.ollama_client import ContextOverflowError
        from engine.llm.context import call_context

        listed = dict(self._listed.get(entry.name, [])).get(remote)
        maximum = self.context_window(entry, listed)
        prompt = call_context.estimated_prompt_tokens(messages, tools)
        if call_context.overflows(prompt, maximum):
            logger.warning("Request to %s not sent: ~%d prompt tokens do not fit its context window (%d)", model,
                           prompt, maximum)
            raise ContextOverflowError(model, prompt, maximum)

    async def chat_stream(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                          think: bool | None = None, options: dict | None = None, *,
                          format: dict | str | None = None) -> AsyncIterator[dict[str, Any]]:
        """Same chunks as OllamaClient.chat_stream: content / thinking pieces, then the final chunk with the counts."""
        entry, key, url, payload, ticket = await self._prepared(model, messages, tools, options, stream=True,
                                                                format=format, think=think)
        stream = (self._anthropic_stream(entry, key, url, payload, model, tools, messages) if entry.provider == ANTHROPIC
                  else self._openai_stream(entry, key, url, payload, model))
        try:
            async with local_server.gpu_use(entry, self._ollama):  # a local server: a generation waits for its answer
                async for piece in stream:
                    if piece.get("done") and not entry.local_gpu:
                        piece = {**piece, "remote": True, **await self._finished(ticket, piece)}
                        ticket = None
                    yield piece
        except BaseException as exc:                    # counted as sent (the budget), then raised as before
            if ticket is not None:
                await self.watch.failed(ticket, exc)
            raise

    async def _finished(self, ticket: Any, final: dict) -> dict:
        return await self.watch.finished(ticket, final) if ticket is not None else {}

    async def _openai_stream(self, entry: Endpoint, key: str, url: str, payload: dict,
                             model: str) -> AsyncIterator[dict[str, Any]]:
        """Chat completions' SSE chunks as OllamaClient.chat_stream chunks (wire.StreamMapper)."""
        mapper, usage, started = StreamMapper(model), {}, time.monotonic()
        async with self._client(entry, key) as client:
            response = await self._send(client, entry, url, payload, model)
            try:
                if response.headers.get("content-type", "").startswith("application/json"):
                    # the server ignored "stream": one JSON answer
                    body = json.loads(await response.aread())
                    yield from_answer(model, body)
                    return
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue                                # SSE comments, event names, keep-alives
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = normalised_chunk(json.loads(data))
                    usage = chunk.get("usage") or usage
                    for piece in mapper.feed(chunk):
                        yield piece
            except httpx.TimeoutException as exc:
                raise errors.timed_out(entry.name) from exc
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                raise errors.stopped(entry.name, str(exc)) from exc
            finally:
                await response.aclose()
        final = mapper.final()
        final.update(usage_fields(usage))
        final["total_duration"] = int((time.monotonic() - started) * 1e9)
        yield final

    async def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None,
                   think: bool | None = None, options: dict | None = None, *,
                   format: dict | str | None = None) -> dict[str, Any]:
        """Same result as OllamaClient.chat (the `message` field)."""
        entry, key, url, payload, ticket = await self._prepared(model, messages, tools, options, stream=False,
                                                                format=format, think=think)
        try:
            async with local_server.gpu_use(entry, self._ollama), self._client(entry, key) as client:
                response = await self._send(client, entry, url, payload, model, stream=False)
                try:
                    body = response.json()
                except ValueError as exc:
                    raise errors.stopped(entry.name, f"not a chat answer: {exc}") from exc
        except BaseException as exc:
            if ticket is not None:
                await self.watch.failed(ticket, exc)
            raise
        if not entry.local_gpu:                         # the live metrics: its counts, marked as left the computer
            from engine.llm.backends.call_metering import note_final

            final = {"done": True, "remote": True, **answer_counts(entry.provider, body)}
            final.update(await self._finished(ticket, final))
            note_final(final, None)
        if entry.provider != ANTHROPIC:
            return answer_message(body)
        message, blocks, _ = anthropic.answer(model, body, anthropic.tool_names(tools))
        self._keep_thinking(messages, message, blocks)
        return message

    async def _anthropic_stream(self, entry: Endpoint, key: str, url: str, payload: dict, model: str,
                                tools, messages: list[dict]) -> AsyncIterator[dict[str, Any]]:
        """The Messages API's SSE events as OllamaClient.chat_stream chunks (anthropic_wire.StreamMapper)."""
        mapper, started = anthropic.StreamMapper(model, anthropic.tool_names(tools)), time.monotonic()
        async with self._client(entry, key) as client:
            response = await self._send(client, entry, url, payload, model)
            try:
                async for line in response.aiter_lines():
                    if line.startswith("data:"):
                        for piece in mapper.feed(json.loads(line[5:].strip() or "{}")):
                            yield piece
            except httpx.TimeoutException as exc:
                raise errors.timed_out(entry.name) from exc
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                raise errors.stopped(entry.name, str(exc)) from exc
            finally:
                await response.aclose()
        final = mapper.final()
        self._keep_thinking(messages, final["message"], mapper.thinking_blocks())
        final["total_duration"] = int((time.monotonic() - started) * 1e9)
        yield final

    def _keep_thinking(self, messages: list[dict], message: dict, blocks: list[dict]) -> None:
        """The signed thinking of a tool step, given back with that step (memory only, anthropic_wire.ThinkingBlocks)."""
        if blocks and message.get("tool_calls"):
            self._thinking.put(anthropic.next_step_key(messages, message["tool_calls"]), blocks)

    async def _send(self, client: httpx.AsyncClient, entry: Endpoint, url: str, payload: dict, model: str,
                    stream: bool = True) -> httpx.Response:
        """POST with one wait for a short rate limit; a refused request raises RemoteModelError (body read)."""
        request = client.build_request("POST", url, json=payload)
        try:
            response = await retry_safe(lambda: client.send(request, stream=stream), method="POST",
                                        attempts=RATE_LIMIT_ATTEMPTS, cap_s=RATE_LIMIT_WAIT_S)
        except httpx.TimeoutException as exc:
            raise errors.timed_out(entry.name) from exc
        except httpx.HTTPError as exc:
            raise errors.unreachable(entry.name, exc) from exc
        if response.status_code == 200:
            return response
        body = (await response.aread()).decode(errors="replace")
        await response.aclose()
        if errors.is_context_overflow(response.status_code, errors.error_detail(body)):
            from engine.llm.backends.ollama_client import ContextOverflowError
            from engine.llm.context import call_context

            prompt = call_context.estimated_prompt_tokens(payload.get("messages") or [], payload.get("tools"))
            raise ContextOverflowError(model, prompt, self.context_window(entry, None))
        raise errors.from_status(entry.name, model, response.status_code, body, retry_after_s(response))


def from_answer(model: str, body: dict) -> dict[str, Any]:
    """A whole (non-streamed) answer as the one final chunk of a stream."""
    usage = body.get("usage") or {}
    choice = (body.get("choices") or [{}])[0]
    finish = choice.get("finish_reason")
    return {"model": model, "message": answer_message(body), "done": True,
            "done_reason": "stop" if finish in (None, "tool_calls") else finish,
            "prompt_eval_count": usage.get("prompt_tokens") or 0, "eval_count": usage.get("completion_tokens") or 0,
            **usage_fields(usage)}


def answer_counts(provider: str, body: dict) -> dict[str, int]:
    """The token counts of a whole (non-streamed) answer, as a final chunk carries them."""
    usage = (body.get("usage") if isinstance(body, dict) else None) or {}
    if provider == ANTHROPIC:
        return {"prompt_eval_count": 0, "eval_count": 0, **anthropic._usage(usage)}
    return {"prompt_eval_count": int(usage.get("prompt_tokens") or 0),
            "eval_count": int(usage.get("completion_tokens") or 0), **usage_fields(usage)}


def attach_remote_models(services: ModelAccess, *, credentials: Credentials | None = None, gate: Gate | None = None,
                         effort: Effort | None = None, transport: httpx.AsyncBaseTransport | None = None,
                         watch: Any = None) -> OpenAICompatibleBackend | None:
    """The backend of remote_models (None when off or without endpoints), registered with the client and registry."""
    settings = services.settings
    backend = OpenAICompatibleBackend(getattr(settings, "remote_models", None), services.ollama,
                                      default_context=settings.ollama.num_ctx, credentials=credentials, gate=gate,
                                      effort=effort, transport=transport, watch=watch)
    if not backend.endpoints:
        return None
    services.ollama.add_backend(backend)
    services.models.extra_sources.append(backend.model_infos)
    services.models.refresh_hooks.append(backend.refresh)      # the endpoints' lists are read with Ollama's
    return backend


__all__ = ["OpenAICompatibleBackend", "answer_counts", "attach_remote_models", "from_answer"]
