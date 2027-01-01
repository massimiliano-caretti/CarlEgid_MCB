"""
OpenAI-compatible API (/v1) to integrate CarlEgid into external editors and
agents: Codex (CLI and VS Code extension), Continue, Cline, Open WebUI...

  GET  /v1/models            "carlegid" (full agent) + the Ollama models
  POST /v1/chat/completions  - model "carlegid": runs the CarlEgid agent with its
                               tools and memories; the conversation appears in the history
                             - other models: forwarded directly to Ollama (the client's
                               tools, e.g. those of Codex, stay managed by the client)
                             - a local GGUF alias (llamacpp.local_models), or an Ollama model
                               switched on for llama-server (llamacpp.models): to CarlEgid's
                               llama-server (local_forward.py); the second goes back to Ollama
                               when no server can start

Security: the API listens only on 127.0.0.1; if an api_key is set in settings.yaml
it is required as "Authorization: Bearer <key>". The actions that would need
permission are denied (there is no window to approve them),
unless integrations.openai_api.auto_approve: true.
"""

from __future__ import annotations
from engine.api.disconnect import answer_unless_disconnected

import json
import logging
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from engine.agents.chat.runner import ChatRunner
from engine.agents.prompts.prompts import FRAMEWORK_NAME
from engine.api.compat.common import (  # noqa: F401 - re-exported: older imports of these names keep working
    AGENT_MODEL_ID,
    CONVERSATION_HEADER,
    MALFORMED_ERRORS,
    TOOL_NOTE_PREFIX,
    agent_text_events,
    agent_turn,
    api_caller,
    check_api_key,
    check_fits_model,
    check_raw_model_access,
    json_object_body,
    message_text,
    prepare_conversation,
    raw_models_visible,
    requested_effort,
    session_key,
    validate_turn,
)
from engine.api.dependencies import get_chat_runner, get_services
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.core.service_views import ChatModels, CompatApi, ModelAccess
from engine.api.compat.local_forward import forward_to_local, is_local_alias, served_by_llamacpp
from engine.llm.catalogue.model_registry import runs_locally
from engine.llm.engines import LLAMACPP, OLLAMA, cache_retention

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def completion_chunk(completion_id: str, model: str, delta: dict, finish_reason: str | None = None) -> str:
    payload = {
        "id": completion_id, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/models")
async def list_models(request: Request, services: ChatModels = Depends(get_services)):
    check_api_key(request, services, allow_x_api_key=True)      # shared by OpenAI and Anthropic clients
    names = [(AGENT_MODEL_ID, FRAMEWORK_NAME)]
    if raw_models_visible(request):                             # a project / collection key: the agent only
        names += [(m.name, m.source) for m in await services.models.list_models()
                  if runs_locally(m) and "embed" not in m.name]          # Ollama's and the local GGUFs (llamacpp)
    # OpenAI fields (id, object, owned_by) plus the Anthropic ones (type, display_name, created_at)
    models = [{"id": name, "object": "model", "owned_by": owner, "type": "model", "display_name": name,
               "created_at": "1970-01-01T00:00:00Z"} for name, owner in names]
    return {"object": "list", "data": models, "has_more": False,
            "first_id": models[0]["id"] if models else None, "last_id": models[-1]["id"] if models else None}


@router.post("/chat/completions")
async def chat_completions(request: Request, services: CompatApi = Depends(get_services),
                           runner: ChatRunner = Depends(get_chat_runner)):
    check_api_key(request, services)
    body = await json_object_body(request)
    retention = cache_retention.enabled(services.settings) and cache_retention.FIELD in body
    try:
        if body.get("model") != AGENT_MODEL_ID:
            check_raw_model_access(request)
            if served_by_llamacpp(services, body):         # CarlEgid's llama-server (local_forward.py)
                if retention:
                    return await _with_retention(request, body, services, LLAMACPP, _to_llamacpp)
                return await answer_unless_disconnected(request, _to_llamacpp(body, services))
            if retention:
                return await _with_retention(request, body, services, OLLAMA, forward_to_ollama)
            return await answer_unless_disconnected(request, forward_to_ollama(body, services))
        if retention:
            return await _with_retention(request, body, services, cache_retention.AGENT,
                                         lambda b, s: run_carlegid_agent(b, request, s, runner))
        return await answer_unless_disconnected(request, run_carlegid_agent(body, request, services, runner))
    except MALFORMED_ERRORS as exc:                  # fields of the wrong type: the client's mistake, not a 500
        logger.warning("Malformed /v1/chat/completions request: %s", exc, exc_info=True)
        raise HTTPException(status_code=400, detail=msg("Malformed request body")) from exc


async def _with_retention(request: Request, body: dict, services: CompatApi, engine: str, answer):
    """
    The client asked for a prompt-cache retention (A63-08, integrations.openai_api.prompt_cache_retention on): checked
    for the engine that serves the request (a 400 when it cannot be honored: residency and engine never change), the
    field taken out of the body, and the retention reported apart from the backend's measured hits.
    """
    try:
        asked = cache_retention.check(cache_retention.take(body), engine, services.settings)
    except cache_retention.RetentionError as exc:
        return JSONResponse(exc.body(), status_code=400)
    report = cache_retention.LEDGER.open(cache_retention.account_of(api_caller(request)), str(body.get("model") or ""),
                                         asked)
    response = await answer_unless_disconnected(request, answer(body, services))
    if isinstance(response, dict):                       # the agent's JSON answer
        response = JSONResponse(response)
    if isinstance(response, JSONResponse) and response.status_code < 400:
        try:
            payload = json.loads(bytes(response.body))
        except ValueError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("usage"), dict):
            payload["usage"][cache_retention.FIELD] = report
            response = JSONResponse(payload, status_code=response.status_code)
    if hasattr(response, "headers"):
        response.headers[cache_retention.HEADER] = cache_retention.header_value(report)
    return response


# ---------------------------------------------------------------------------
# Direct forwarding to Ollama (the OpenAI-compatible endpoint of Ollama)
# ---------------------------------------------------------------------------

def _unreachable(exc: Exception) -> str:
    return f"Ollama is not reachable or did not answer: {type(exc).__name__}: {exc}"[:2000]


async def _too_long_for_model(body: dict, services: ModelAccess) -> JSONResponse | None:
    """
    OpenAI's "context_length_exceeded" error when the request cannot fit the model's largest context (Ollama would
    cut the start of it silently); None = it fits, or the model / its maximum is unknown (forwarded as before).
    """
    try:
        model = await services.models.get(str(body.get("model") or ""))
    except Exception:                                # the check is a help: the request is forwarded as before
        return None
    if model is None:
        return None
    messages = [{"role": "user", "content": message_text(m)} for m in body.get("messages") or [] if isinstance(m, dict)]
    tools = body.get("tools") if isinstance(body.get("tools"), list) else None
    try:
        check_fits_model(services, model, messages, tools)
    except HTTPException as exc:
        return JSONResponse({"error": {"message": str(exc.detail), "type": "invalid_request_error", "param": "messages",
                                       "code": "context_length_exceeded"}}, status_code=400)
    return None


async def _to_llamacpp(body: dict, services: ModelAccess):
    """A local GGUF alias: its server or a clear error. An Ollama model switched on: Ollama when no server starts."""
    if is_local_alias(services, str(body["model"])):
        return await forward_to_local(body, services)
    refusal = await _too_long_for_model(body, services)
    if refusal is not None:
        return refusal
    return await forward_to_local(body, services, fallback=lambda: forward_to_ollama(body, services))


async def forward_to_ollama(body: dict, services: ModelAccess):
    refusal = await _too_long_for_model(body, services)
    if refusal is not None:
        return refusal
    url = f"{services.settings.ollama.base_url}/v1/chat/completions"
    timeout = httpx.Timeout(services.settings.ollama.request_timeout_s, connect=10)
    if not body.get("stream"):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=body)
        except httpx.HTTPError as exc:             # Ollama down or not answering: the upstream failed, not CarlEgid
            return JSONResponse({"error": {"message": _unreachable(exc)}}, status_code=502)
        try:
            return JSONResponse(response.json(), status_code=response.status_code)
        except ValueError:
            return JSONResponse({"error": {"message": response.text[:2000]}}, status_code=response.status_code or 502)

    async def relay():
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, json=body) as response:
                    if response.status_code >= 400:
                        detail = (await response.aread()).decode(errors="replace")[:2000]
                        yield f"data: {json.dumps({'error': {'message': detail}})}\n\n".encode()
                        return
                    async for chunk in response.aiter_raw():
                        yield chunk
        except httpx.HTTPError as exc:             # the stream has already started: the error travels as an event
            yield f"data: {json.dumps({'error': {'message': _unreachable(exc)}})}\n\n".encode()
    return StreamingResponse(relay(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# CarlEgid agent
# ---------------------------------------------------------------------------

async def run_carlegid_agent(body: dict, request: Request, services: CompatApi, runner: ChatRunner):
    messages = body.get("messages") or []
    if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
        raise HTTPException(status_code=400, detail=msg("Malformed request body"))
    if not messages or messages[-1].get("role") != "user":
        raise HTTPException(status_code=400, detail=msg("The last message must be from the user"))
    turn = agent_turn(services, request, messages, requested_effort(request))
    validate_turn(runner, turn)
    completion_id = f"chatcmpl-{new_id()}"

    def events():
        return agent_text_events(services, runner, turn)

    if not body.get("stream"):
        text = "".join([piece async for piece in events()])
        return {
            "id": completion_id, "object": "chat.completion", "created": int(time.time()), "model": AGENT_MODEL_ID,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }

    async def stream():
        yield completion_chunk(completion_id, AGENT_MODEL_ID, {"role": "assistant", "content": ""})
        async for piece in events():
            yield completion_chunk(completion_id, AGENT_MODEL_ID, {"content": piece})
        yield completion_chunk(completion_id, AGENT_MODEL_ID, {}, finish_reason="stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
