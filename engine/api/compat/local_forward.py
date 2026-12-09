"""
/v1/chat/completions for a model CarlEgid's own llama-server serves: the body goes as it is to the server, started on
demand and held for the request (idle stop, VRAM yield and the GPU lock as for CarlEgid's own calls). A client
(OpenCode, Hermes Agent, pi) keeps one stable address, CarlEgid's /v1, whatever port the server got. Two kinds:

  - a local GGUF model (llamacpp.local_models) and its aliases: Ollama does not have it, so a server that cannot
    start is a clear error; the alias's adapter is added ("lora" field, local_serving.py);
  - an Ollama model switched on for llama-server (llamacpp.models, Settings): the server reads Ollama's own file.
    Ollama never loads a second copy of it beside the server, and when the server cannot start (no GPU, busy) the
    request goes to Ollama as before (`fallback`). A request with images stays on Ollama (the vision projector).

The legacy /v1/completions (UNS-21, completions.py) goes the same way with path="/v1/completions": its prompt sizes
the server's context.

A request with tools (a coding harness) counts as kind CODE for the drafter rule when it starts the server
(engine/llm/context/request_kind.py tell_api_request); one without tools stays of no kind (the mean of the kinds).
"""

from __future__ import annotations

import json
from typing import Awaitable, Callable

import httpx
from fastapi.responses import JSONResponse, StreamingResponse

from engine.core.platform.http_client import make_client
from engine.core.service_views import ModelAccess
from engine.llm.backends.llamacpp.common import BackendUnavailable
from engine.llm.context import request_kind

IMAGE_PARTS = {"image_url", "input_image", "image"}


def is_local_alias(services: ModelAccess, model: str) -> bool:
    backend = getattr(services, "llamacpp", None)
    return backend is not None and backend.local_model(model) is not None


def _has_images(body: dict) -> bool:
    for message in body.get("messages") or []:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(message, dict) and message.get("images"):
            return True
        if isinstance(content, list) and any(isinstance(p, dict) and p.get("type") in IMAGE_PARTS for p in content):
            return True
    return False


def served_by_llamacpp(services: ModelAccess, body: dict) -> bool:
    """A local GGUF alias, or an Ollama model switched on for llama-server (and not cooling down after a failure)."""
    backend, model = getattr(services, "llamacpp", None), str(body.get("model") or "")
    if backend is None or not model:
        return False
    return backend.local_model(model) is not None or (backend.handles(model) and not _has_images(body))


def _error(message: str, status: int = 503) -> JSONResponse:
    return JSONResponse({"error": {"message": message[:2000], "type": "server_error"}}, status_code=status)


def _request(body: dict) -> tuple[list, list | None, int]:
    """The messages, tools and answer length the server's context must hold."""
    messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    if not messages and isinstance(body.get("prompt"), str):          # /v1/completions: the prompt is the request
        messages = [{"role": "user", "content": body["prompt"]}]
    tools = body.get("tools") if isinstance(body.get("tools"), list) else None
    return messages, tools, int(body.get("max_tokens") or body.get("max_completion_tokens") or 0)


def _server_body(body: dict, fields: dict) -> dict:
    """The body for llama-server: Ollama's way of switching thinking off (reasoning_effort "none") kept."""
    sent = {**body, **fields}
    if body.get("reasoning_effort") == "none" and "chat_template_kwargs" not in body:
        sent["chat_template_kwargs"] = {"enable_thinking": False}
    return sent


async def forward_to_local(body: dict, services: ModelAccess, path: str = "/v1/chat/completions",
                           fallback: Callable[[], Awaitable] | None = None):
    """
    The request answered by llama-server at `path` (JSON, or the SSE stream relayed as it comes). fallback: the
    answer when the server cannot be started for this request (an Ollama model); None = a clear error (a local GGUF).
    """
    backend = services.llamacpp
    model, request = str(body["model"]), _request(body)
    timeout = httpx.Timeout(float(getattr(services.settings.llamacpp, "request_timeout_s", 900) or 900), connect=10)
    request_kind.tell_api_request(request[1])         # with tools: a coding harness, CODE for the drafter choice
    if not body.get("stream"):
        try:
            async with backend.local_session(model, *request) as (base_url, fields):
                async with make_client("stream", timeout=timeout) as client:
                    response = await client.post(f"{base_url}{path}", json=_server_body(body, fields))
        except BackendUnavailable as exc:                # not started: nothing was sent to the server
            if fallback is not None:
                return await fallback()
            return _error(f"{model}: {exc}")
        except (httpx.HTTPError, RuntimeError) as exc:   # LocalModelUnavailable included
            return _error(f"{model}: {exc}")
        try:
            return JSONResponse(response.json(), status_code=response.status_code)
        except ValueError:
            return _error(response.text, response.status_code or 502)

    async def relay():
        request_kind.tell_api_request(request[1])     # the stream runs in the response's task: told there too
        try:
            async with backend.local_session(model, *request) as (base_url, fields):
                async with make_client("stream", timeout=timeout) as client:
                    async with client.stream("POST", f"{base_url}{path}", json=_server_body(body, fields)) as response:
                        if response.status_code >= 400:
                            detail = (await response.aread()).decode(errors="replace")[:2000]
                            yield f"data: {json.dumps({'error': {'message': detail}})}\n\n".encode()
                            return
                        async for chunk in response.aiter_raw():
                            yield chunk
        except BackendUnavailable as exc:                # not started, nothing relayed yet: Ollama answers instead
            if fallback is None:
                yield f"data: {json.dumps({'error': {'message': f'{model}: {exc}'[:2000]}})}\n\n".encode()
                return
            answer = await fallback()
            if isinstance(answer, StreamingResponse):
                async for chunk in answer.body_iterator:
                    yield chunk if isinstance(chunk, bytes) else str(chunk).encode()
            else:                                         # a refusal (JSON) of the fallback: as an event
                yield b"data: " + bytes(answer.body) + b"\n\n"
        except (httpx.HTTPError, RuntimeError) as exc:     # started: the error travels as an event
            yield f"data: {json.dumps({'error': {'message': f'{model}: {exc}'[:2000]}})}\n\n".encode()
    return StreamingResponse(relay(), media_type="text/event-stream")
