"""
OpenAI-compatible text endpoints beyond chat (UNS-21), OpenAI API spec 2.3.0 (v1_shapes.py):

  POST /v1/completions   the legacy text completion {model, prompt, max_tokens, stream, echo, ...}
                         - model "carlegid": the prompt is one user message to the CarlEgid agent (its chat in
                           CarlEgid's own space, like /v1/chat/completions); object "text_completion"
                         - a local GGUF alias (llamacpp.local_models): its llama-server's /v1/completions
                         - an Ollama model switched on for llama-server (llamacpp.models): the same,
                           Ollama's when no server can start
                         - another local model: Ollama's own /v1/completions, the body as the client sent it
  POST /v1/embeddings    vectors of CarlEgid's embedding model (memory.embedding_model, through the same
                         OllamaClient.embed as the memory: its cache, GPU coordination, device policy and the
                         memory.embedding_server option); "carlegid", that model's name or an OpenAI
                         "text-embedding-*" name ask for it; another installed embedding model is used as named

Security as every /v1 route (common.py): the api_key or a per-user key, never from web pages; a key bound to a
project or a collection opens only the agent. A forwarded request waits for the chat turns in progress when its
model would evict the chat's one (gpu_admission.py).
"""

from __future__ import annotations

import base64
import fnmatch
import json
import logging
import sys
import time
from array import array

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from engine.agents.chat.runner import ChatRunner
from engine.api.compat.common import (AGENT_MODEL_ID, MALFORMED_ERRORS, agent_text_events, agent_turn, check_api_key,
                                      check_raw_model_access, json_object_body, requested_effort, validate_turn)
from engine.api.compat.gpu_admission import admit_llm
from engine.api.compat.local_forward import forward_to_local, is_local_alias, served_by_llamacpp
from engine.api.compat.v1_shapes import error, invalid, note_usage, unavailable
from engine.api.dependencies import get_chat_runner, get_services
from engine.api.disconnect import answer_unless_disconnected
from engine.core.i18n import msg
from engine.core.platform.http_client import make_client
from engine.core.ids import new_id
from engine.core.service_views import CompatApi, ModelAccess

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

MAX_EMBEDDING_INPUTS = 2048          # the spec's limit of one request
OPENAI_EMBEDDING_NAMES = "text-embedding-*"


# ---------------------------------------------------------------------------
# /v1/completions
# ---------------------------------------------------------------------------

def single_prompt(body: dict) -> str | None:
    """The request's prompt: a string, or a list holding one string (None = anything else)."""
    prompt = body.get("prompt")
    if isinstance(prompt, list) and len(prompt) == 1:
        prompt = prompt[0]
    return prompt if isinstance(prompt, str) else None


def completion_chunk(completion_id: str, model: str, text: str, finish_reason: str | None = None) -> str:
    payload = {"id": completion_id, "object": "text_completion", "created": int(time.time()), "model": model,
               "choices": [{"text": text, "index": 0, "logprobs": None, "finish_reason": finish_reason}]}
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/completions")
async def completions(request: Request, services: CompatApi = Depends(get_services),
                      runner: ChatRunner = Depends(get_chat_runner)):
    check_api_key(request, services)
    body = await json_object_body(request)
    model, prompt = str(body.get("model") or ""), single_prompt(body)
    if not model:
        return invalid("model is required", "model")
    if prompt is None:
        return invalid("prompt must be one string (one prompt per request; token arrays are not supported)", "prompt")
    try:
        if model == AGENT_MODEL_ID:
            return await answer_unless_disconnected(request, agent_completion(body, prompt, request, services, runner))
        check_raw_model_access(request)
        forwarded = {**body, "prompt": prompt}
        if is_local_alias(services, model):
            return await answer_unless_disconnected(request, forward_to_local(forwarded, services, "/v1/completions"))
        if served_by_llamacpp(services, forwarded):    # an Ollama model switched on: Ollama only if no server starts
            return await answer_unless_disconnected(request, forward_to_local(
                forwarded, services, "/v1/completions", fallback=lambda: forward_completion(forwarded, services)))
        return await answer_unless_disconnected(request, forward_completion(forwarded, services))
    except MALFORMED_ERRORS as exc:
        logger.warning("Malformed /v1/completions request: %s", exc, exc_info=True)
        raise HTTPException(status_code=400, detail=msg("Malformed request body")) from exc


async def agent_completion(body: dict, prompt: str, request: Request, services: CompatApi, runner: ChatRunner):
    if not prompt.strip():
        return invalid("prompt is empty", "prompt")
    turn = agent_turn(services, request, [{"role": "user", "content": prompt}], requested_effort(request))
    validate_turn(runner, turn)
    completion_id = f"cmpl-{new_id()}"
    echo = prompt if body.get("echo") is True else ""

    if not body.get("stream"):
        text = echo + "".join([piece async for piece in agent_text_events(services, runner, turn)])
        return {"id": completion_id, "object": "text_completion", "created": int(time.time()), "model": AGENT_MODEL_ID,
                "choices": [{"text": text, "index": 0, "logprobs": None, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}

    async def stream():
        if echo:
            yield completion_chunk(completion_id, AGENT_MODEL_ID, echo)
        async for piece in agent_text_events(services, runner, turn):
            yield completion_chunk(completion_id, AGENT_MODEL_ID, piece)
        yield completion_chunk(completion_id, AGENT_MODEL_ID, "", finish_reason="stop")
        yield "data: [DONE]\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream")


def _unreachable(exc: Exception) -> str:
    return f"Ollama is not reachable or did not answer: {type(exc).__name__}: {exc}"[:2000]


async def forward_completion(body: dict, services: ModelAccess):
    """Ollama's /v1/completions, after the context check and the GPU admission (gpu_admission.py)."""
    from engine.api.compat.openai import _too_long_for_model

    model = str(body["model"])
    refusal = await _too_long_for_model({"model": model, "messages": [{"role": "user", "content": body["prompt"]}]},
                                        services)
    if refusal is not None:
        return refusal
    await admit_llm(services, model)
    url = f"{services.settings.ollama.base_url}/v1/completions"
    timeout = httpx.Timeout(services.settings.ollama.request_timeout_s, connect=10)
    gpu = services.ollama.gpu
    if not body.get("stream"):
        try:
            async with gpu.shared():
                async with make_client("stream", timeout=timeout) as client:
                    response = await client.post(url, json=body)
        except httpx.HTTPError as exc:
            return unavailable(_unreachable(exc), 502)
        try:
            return JSONResponse(response.json(), status_code=response.status_code)
        except ValueError:
            return unavailable(response.text, response.status_code or 502)

    async def relay():
        try:
            async with gpu.shared():
                async with make_client("stream", timeout=timeout) as client:
                    async with client.stream("POST", url, json=body) as response:
                        if response.status_code >= 400:
                            detail = (await response.aread()).decode(errors="replace")[:2000]
                            yield f"data: {json.dumps({'error': {'message': detail}})}\n\n".encode()
                            return
                        async for chunk in response.aiter_raw():
                            yield chunk
        except httpx.HTTPError as exc:
            yield f"data: {json.dumps({'error': {'message': _unreachable(exc)}})}\n\n".encode()
    return StreamingResponse(relay(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# /v1/embeddings
# ---------------------------------------------------------------------------

def embedding_inputs(raw) -> list[str] | str:
    """The texts of `input` (a string or a list of strings), or why the request is refused."""
    texts = [raw] if isinstance(raw, str) else raw
    if not isinstance(texts, list) or not texts:
        return "input must be a string or a non-empty list of strings"
    if not all(isinstance(text, str) for text in texts):
        return "input must hold strings: token arrays are not supported"
    if len(texts) > MAX_EMBEDDING_INPUTS:
        return f"input holds more than {MAX_EMBEDDING_INPUTS} items"
    if any(not text for text in texts):
        return "input must not contain empty strings"
    return texts


async def embedding_model(services: ModelAccess, requested: str) -> str | None:
    """The model serving the request: CarlEgid's own one, or an installed embedding model named by the client."""
    own = str(getattr(services.settings.memory, "embedding_model", "") or "")
    if requested in ("", AGENT_MODEL_ID, own) or fnmatch.fnmatch(requested, OPENAI_EMBEDDING_NAMES):
        return own or None
    try:
        info = await services.models.get(requested)
    except Exception:                                  # the catalogue unreachable: only the own model is known
        return None
    if info is not None and ("embedding" in (info.capabilities or []) or "embed" in info.name):
        return info.name
    return None


def base64_vector(vector: list[float]) -> str:
    """OpenAI's base64 encoding: the float32 values, little-endian."""
    values = array("f", vector)
    if sys.byteorder != "little":
        values.byteswap()
    return base64.b64encode(values.tobytes()).decode("ascii")


@router.post("/embeddings")
async def embeddings(request: Request, services: CompatApi = Depends(get_services)):
    check_api_key(request, services)
    body = await json_object_body(request)
    check_raw_model_access(request)
    texts = embedding_inputs(body.get("input"))
    if isinstance(texts, str):
        return invalid(texts, "input")
    encoding = body.get("encoding_format") or "float"
    if encoding not in ("float", "base64"):
        return invalid("encoding_format must be float or base64", "encoding_format")
    model = await embedding_model(services, str(body.get("model") or ""))
    if model is None:
        return error(f"The model {body.get('model')!r} is not an embedding model of this computer", 404,
                     param="model", code="model_not_found")
    try:
        vectors = await answer_unless_disconnected(request, services.ollama.embed(model, texts))
    except Exception as exc:                           # Ollama down, paused after a timeout, the server unreachable
        logger.warning("/v1/embeddings failed: %s", exc)
        return unavailable(f"The embedding model {model} did not answer: {type(exc).__name__}: {exc}")
    if not isinstance(vectors, list):                  # the client went away: answer_unless_disconnected's reply
        return vectors
    dimensions = body.get("dimensions")
    if dimensions is not None and vectors and dimensions != len(vectors[0]):
        return invalid(f"{model} gives {len(vectors[0])} dimensions only", "dimensions")
    from engine.llm.context.context_builder.tokens import estimate_text_tokens

    tokens = sum(estimate_text_tokens(text) for text in texts)
    note_usage(request, tokens, 0)
    encode = base64_vector if encoding == "base64" else list
    return {"object": "list", "model": model,
            "data": [{"object": "embedding", "index": index, "embedding": encode(vector)}
                     for index, vector in enumerate(vectors)],
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens}}
