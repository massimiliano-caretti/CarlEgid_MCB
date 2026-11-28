"""
/v1/chat/completions for a local GGUF model (llamacpp.local_models) and its aliases: the body goes as it is to
CarlEgid's own llama-server, started on demand and held for the request (idle stop, VRAM yield and the GPU lock as
for CarlEgid's own calls), with the alias's adapter added ("lora" field, local_serving.py). A client (OpenCode,
Hermes Agent, pi) keeps one stable address, CarlEgid's /v1, whatever port the server got. The legacy /v1/completions
(UNS-21, completions.py) goes the same way with path="/v1/completions": its prompt sizes the server's context.
"""

from __future__ import annotations

import json

import httpx
from fastapi.responses import JSONResponse, StreamingResponse

from engine.core.platform.http_client import make_client
from engine.core.service_views import ModelAccess


def is_local_alias(services: ModelAccess, model: str) -> bool:
    backend = getattr(services, "llamacpp", None)
    return backend is not None and backend.local_model(model) is not None


def _error(message: str, status: int = 503) -> JSONResponse:
    return JSONResponse({"error": {"message": message[:2000], "type": "server_error"}}, status_code=status)


def _request(body: dict) -> tuple[list, list | None, int]:
    """The messages, tools and answer length the server's context must hold."""
    messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    if not messages and isinstance(body.get("prompt"), str):          # /v1/completions: the prompt is the request
        messages = [{"role": "user", "content": body["prompt"]}]
    tools = body.get("tools") if isinstance(body.get("tools"), list) else None
    return messages, tools, int(body.get("max_tokens") or body.get("max_completion_tokens") or 0)


async def forward_to_local(body: dict, services: ModelAccess, path: str = "/v1/chat/completions"):
    """The request answered by llama-server at `path` (JSON, or the SSE stream relayed as it comes)."""
    backend = services.llamacpp
    model, request = str(body["model"]), _request(body)
    timeout = httpx.Timeout(float(getattr(services.settings.llamacpp, "request_timeout_s", 900) or 900), connect=10)
    if not body.get("stream"):
        try:
            async with backend.local_session(model, *request) as (base_url, fields):
                async with make_client("stream", timeout=timeout) as client:
                    response = await client.post(f"{base_url}{path}", json={**body, **fields})
        except (httpx.HTTPError, RuntimeError) as exc:
            return _error(f"{model}: {exc}")
        try:
            return JSONResponse(response.json(), status_code=response.status_code)
        except ValueError:
            return _error(response.text, response.status_code or 502)

    async def relay():
        try:
            async with backend.local_session(model, *request) as (base_url, fields):
                async with make_client("stream", timeout=timeout) as client:
                    async with client.stream("POST", f"{base_url}{path}",
                                             json={**body, **fields}) as response:
                        if response.status_code >= 400:
                            detail = (await response.aread()).decode(errors="replace")[:2000]
                            yield f"data: {json.dumps({'error': {'message': detail}})}\n\n".encode()
                            return
                        async for chunk in response.aiter_raw():
                            yield chunk
        except (httpx.HTTPError, RuntimeError) as exc:     # started: the error travels as an event
            yield f"data: {json.dumps({'error': {'message': f'{model}: {exc}'[:2000]}})}\n\n".encode()
    return StreamingResponse(relay(), media_type="text/event-stream")
