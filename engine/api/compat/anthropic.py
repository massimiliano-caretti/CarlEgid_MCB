"""
Anthropic-compatible API (Messages) to use CarlEgid from clients that speak the Anthropic protocol
(Claude Code with ANTHROPIC_BASE_URL=http://127.0.0.1:8770, Cline/Continue "Anthropic" providers...).

  POST /v1/messages               - model "carlegid": runs the CarlEgid agent with its tools and memories
                                    (the conversation appears in the history); the client's tools are not used
                                  - other models: a local Ollama model answers with the CLIENT's tools
                                    (tool_use / tool_result are mapped to Ollama tool calls)
  POST /v1/messages/count_tokens  estimate of the input tokens
  GET  /v1/models                 shared with the OpenAI route (it carries the Anthropic fields too)

Supported: system (string or text blocks), messages with text / image (base64) / tool_use / tool_result /
thinking blocks, tools (input_schema), tool_choice "none", thinking enabled/disabled, max_tokens,
temperature/top_p/top_k, stop_sequences; streaming SSE (message_start, content_block_start/delta/stop,
message_delta, message_stop) and non-streaming answers. Usage reports input/output tokens from Ollama and
cache_read_input_tokens / cache_creation_input_tokens = 0 (not known).

Security: the same rules as the OpenAI route (engine/api/compat/common.py); the key can also be sent as
"x-api-key", as Anthropic clients do.
"""

from __future__ import annotations
from engine.api.disconnect import answer_unless_disconnected

import json
import logging
import re
from typing import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from engine.agents.chat.runner import ChatRunner
from engine.api.compat.common import (
    AGENT_MODEL_ID,
    DEFAULT_MAX_TOKENS,
    MALFORMED_ERRORS,
    agent_text_events,
    agent_turn,
    check_api_key,
    check_raw_model_access,
    estimate_request_tokens,
    function_tool,
    model_options,
    requested_effort,
    resolve_forward_model,
    sse_event,
    stream_local_model,
    validate_turn,
)
from engine.api.dependencies import get_chat_runner, get_services
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.llm.catalogue.model_registry import runs_locally
from engine.llm.context.context_builder import CHARS_PER_TOKEN, estimate_text_tokens
from engine.core.service_views import CompatApi, ConversationStorage, ModelAccess

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["Anthropic compatibility"])

STOP_REASONS = {"length": "max_tokens"}


# ---------------------------------------------------------------------------
# Errors in the Anthropic format
# ---------------------------------------------------------------------------

def error_response(status: int, message: str, kind: str = "invalid_request_error") -> JSONResponse:
    return JSONResponse({"type": "error", "error": {"type": kind, "message": str(message)}}, status_code=status)


ERROR_KINDS = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error",
               404: "not_found_error", 409: "invalid_request_error", 429: "rate_limit_error"}


def as_error(exc: HTTPException) -> JSONResponse:
    return error_response(exc.status_code, exc.detail, ERROR_KINDS.get(exc.status_code, "api_error"))


# ---------------------------------------------------------------------------
# Request conversion: Anthropic -> Ollama
# ---------------------------------------------------------------------------

# Claude Code's attribution line ("x-anthropic-billing-header: cc_version=...; cch=...;") changes at every request: at
# the head of the system prompt it made the local model read the whole prompt again at each step (no prefix cache).
# It is billing metadata for Anthropic's cloud, meaningless here: dropped (2026-11-27; Unsloth Studio does the same).
ATTRIBUTION_LINE = re.compile(r"^x-anthropic-billing-header:[^\n]*\n?", re.MULTILINE)


def system_text(system) -> str:
    if isinstance(system, list):
        text = "\n\n".join(block.get("text", "") for block in system
                            if isinstance(block, dict) and block.get("type") == "text"
                            and not str(block.get("text", "")).startswith("x-anthropic-billing-header:"))
    else:
        text = system or ""
    return ATTRIBUTION_LINE.sub("", text) if "x-anthropic-billing-header:" in text else text


def blocks_of(content) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content or [] if isinstance(block, dict)]


def tool_result_text(content) -> str:
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, dict) and block.get("type") == "image":
                parts.append("[image]")
        return "\n".join(parts)
    return "" if content is None else str(content)


def to_ollama_messages(body: dict) -> list[dict]:
    """Anthropic system + messages -> Ollama chat messages (tool_use -> tool_calls, tool_result -> role "tool")."""
    messages: list[dict] = []
    system = system_text(body.get("system"))
    if system:
        messages.append({"role": "system", "content": system})
    tool_names: dict[str, str] = {}
    for message in body.get("messages") or []:
        role = message.get("role")
        if role == "assistant":
            text, thinking, calls = [], [], []
            for block in blocks_of(message.get("content")):
                kind = block.get("type")
                if kind == "text":
                    text.append(block.get("text", ""))
                elif kind == "thinking":
                    thinking.append(block.get("thinking", ""))
                elif kind == "tool_use":
                    tool_names[block.get("id", "")] = block.get("name", "")
                    calls.append({"function": {"name": block.get("name", ""), "arguments": block.get("input") or {}}})
            converted: dict = {"role": "assistant", "content": "".join(text)}
            if thinking:
                converted["thinking"] = "".join(thinking)
            if calls:
                converted["tool_calls"] = calls
            messages.append(converted)
            continue
        # user: the tool results become "tool" messages (in order), the rest one user message
        text, images = [], []
        for block in blocks_of(message.get("content")):
            kind = block.get("type")
            if kind == "tool_result":
                output = tool_result_text(block.get("content"))
                if block.get("is_error"):
                    output = f"ERROR: {output}"
                messages.append({"role": "tool", "content": output,
                                 "tool_name": tool_names.get(block.get("tool_use_id", ""), "")})
            elif kind == "text":
                text.append(block.get("text", ""))
            elif kind == "image":
                source = block.get("source") or {}
                if source.get("type") == "base64" and source.get("data"):
                    images.append(source["data"])
        if text or images:
            converted = {"role": "user", "content": "\n".join(text)}
            if images:
                converted["images"] = images
            messages.append(converted)
    return messages


def to_ollama_tools(body: dict) -> list[dict] | None:
    """Client tools (custom tools with input_schema); server tools of Anthropic (web search...) are skipped."""
    choice = body.get("tool_choice") or {}
    if isinstance(choice, dict) and choice.get("type") == "none":
        return None
    tools = [function_tool(t["name"], t.get("description", ""), t.get("input_schema"))
             for t in body.get("tools") or [] if isinstance(t, dict) and t.get("name") and "input_schema" in t]
    return tools or None


def thinking_flag(body: dict, model) -> bool | None:
    """Reasoning: only for models that have it; absent or disabled -> no reasoning (Anthropic semantics)."""
    if not model.has_thinking:
        return None
    thinking = body.get("thinking") or {}
    return isinstance(thinking, dict) and thinking.get("type") in ("enabled", "adaptive")


def sampling_of(body: dict) -> dict:
    sampling = {key: body.get(key) for key in ("temperature", "top_p", "top_k")}
    if body.get("stop_sequences"):
        sampling["stop"] = list(body["stop_sequences"])
    return sampling


def usage(input_tokens: int, output_tokens: int) -> dict:
    return {"input_tokens": input_tokens, "output_tokens": output_tokens,
            "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


def message_envelope(message_id: str, model: str, content: list[dict], stop_reason: str | None, use: dict) -> dict:
    return {"id": message_id, "type": "message", "role": "assistant", "model": model, "content": content,
            "stop_reason": stop_reason, "stop_sequence": None, "usage": use}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post("/messages")
async def create_message(request: Request, services: CompatApi = Depends(get_services),
                         runner: ChatRunner = Depends(get_chat_runner)):
    try:
        check_api_key(request, services, allow_x_api_key=True)
    except HTTPException as exc:
        return as_error(exc)
    try:
        body = await request.json()
    except ValueError:
        return error_response(400, "invalid JSON body")
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list) or not body["messages"]:
        return error_response(400, "messages: at least one message is required")
    if not all(isinstance(message, dict) for message in body["messages"]):
        return error_response(400, "messages: every message must be an object")
    try:
        if body.get("model") == AGENT_MODEL_ID:
            return await answer_unless_disconnected(request, run_agent(body, request, services, runner))
        check_raw_model_access(request)
        return await answer_unless_disconnected(request, forward_to_model(body, services))
    except HTTPException as exc:
        return as_error(exc)
    except MALFORMED_ERRORS as exc:                  # fields of the wrong type: the client's mistake, not a 500
        logger.warning("Malformed /v1/messages request: %s", exc, exc_info=True)
        return error_response(400, f"malformed request: {exc}")


@router.post("/messages/count_tokens")
async def count_tokens(request: Request, services: ConversationStorage = Depends(get_services)):
    try:
        check_api_key(request, services, allow_x_api_key=True)
    except HTTPException as exc:
        return as_error(exc)
    try:
        body = await request.json()
        return {"input_tokens": estimate_request_tokens(to_ollama_messages(body), to_ollama_tools(body))}
    except MALFORMED_ERRORS as exc:                  # invalid JSON or fields of the wrong type
        return error_response(400, f"malformed request: {exc}")


# ---------------------------------------------------------------------------
# Local model with the client's tools
# ---------------------------------------------------------------------------

async def forward_to_model(body: dict, services: ModelAccess):
    requested = str(body.get("model") or "")
    available = {m.name for m in await services.models.list_models() if runs_locally(m)}
    model_name = resolve_forward_model(services, requested, available)
    model = await services.models.get(model_name) if model_name else None
    if model is None:
        raise HTTPException(status_code=404, detail=msg("Model not available: {model}. Import it or choose another one.",
                                                         model=requested))
    messages = to_ollama_messages(body)
    tools = to_ollama_tools(body) if model.has_tools else None
    max_tokens = int(body.get("max_tokens") or DEFAULT_MAX_TOKENS)
    options = await model_options(services, model, messages, tools, max_tokens, sampling_of(body))
    think = thinking_flag(body, model)
    fragments = stream_local_model(services, model.name, messages, tools, think, options)
    message_id = f"msg_{new_id()}"
    if body.get("stream"):
        estimate = estimate_request_tokens(messages, tools)
        return StreamingResponse(stream_events(fragments, message_id, requested, estimate), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})
    return await collect(fragments, message_id, requested)


async def collect(fragments: AsyncIterator[dict], message_id: str, model: str) -> dict:
    """Non-streaming answer: thinking, text and tool_use blocks in order."""
    thinking, text, content, done = "", "", [], {}
    async for fragment in fragments:
        if "thinking" in fragment:
            thinking += fragment["thinking"]
        elif "text" in fragment:
            text += fragment["text"]
        elif "tool_call" in fragment:
            content.append({"type": "tool_use", "id": f"toolu_{new_id()}", "name": fragment["tool_call"]["name"],
                            "input": fragment["tool_call"]["arguments"]})
        elif "done" in fragment:
            done = fragment["done"]
    head = []
    if thinking:
        head.append({"type": "thinking", "thinking": thinking, "signature": ""})
    if text:
        head.append({"type": "text", "text": text})
    content = head + content
    has_calls = any(block["type"] == "tool_use" for block in content)
    stop = "tool_use" if has_calls else STOP_REASONS.get(done.get("done_reason"), "end_turn")
    return message_envelope(message_id, model, content, stop,
                            usage(done.get("input_tokens", 0), done.get("output_tokens", 0)))


async def stream_events(fragments: AsyncIterator[dict], message_id: str, model: str, input_estimate: int) -> AsyncIterator[str]:
    """
    Anthropic streaming: message_start, then one content block at a time (thinking, text, tool_use) with
    content_block_start / *_delta / content_block_stop, then message_delta (stop_reason, usage) and message_stop.
    """
    yield sse_event("message_start", {"type": "message_start",
                                      "message": message_envelope(message_id, model, [], None, usage(input_estimate, 0))})
    index, open_kind, has_calls, done = -1, None, False, {}

    def close_block():
        events = []
        if open_kind == "thinking":
            events.append(sse_event("content_block_delta", {"type": "content_block_delta", "index": index,
                                                            "delta": {"type": "signature_delta", "signature": ""}}))
        if open_kind:
            events.append(sse_event("content_block_stop", {"type": "content_block_stop", "index": index}))
        return events

    try:
        async for fragment in fragments:
            if "done" in fragment:
                done = fragment["done"]
                continue
            kind = "thinking" if "thinking" in fragment else "text" if "text" in fragment else "tool_use"
            if kind != open_kind or kind == "tool_use":
                for event in close_block():
                    yield event
                index += 1
                open_kind = kind
                if kind == "thinking":
                    block = {"type": "thinking", "thinking": "", "signature": ""}
                elif kind == "text":
                    block = {"type": "text", "text": ""}
                else:
                    has_calls = True
                    block = {"type": "tool_use", "id": f"toolu_{new_id()}", "name": fragment["tool_call"]["name"], "input": {}}
                yield sse_event("content_block_start", {"type": "content_block_start", "index": index, "content_block": block})
            if kind == "thinking":
                delta = {"type": "thinking_delta", "thinking": fragment["thinking"]}
            elif kind == "text":
                delta = {"type": "text_delta", "text": fragment["text"]}
            else:
                delta = {"type": "input_json_delta",
                         "partial_json": json.dumps(fragment["tool_call"]["arguments"], ensure_ascii=False)}
            yield sse_event("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta})
    except Exception as exc:                  # the model failed mid-stream: an error event, as the Anthropic API does
        logger.warning("Anthropic-compatible stream failed: %s", exc)
        yield sse_event("error", {"type": "error", "error": {"type": "api_error", "message": f"{type(exc).__name__}: {exc}"}})
        return
    for event in close_block():
        yield event
    stop = "tool_use" if has_calls else STOP_REASONS.get(done.get("done_reason"), "end_turn")
    yield sse_event("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                      "usage": usage(done.get("input_tokens", input_estimate), done.get("output_tokens", 0))})
    yield sse_event("message_stop", {"type": "message_stop"})


# ---------------------------------------------------------------------------
# CarlEgid agent
# ---------------------------------------------------------------------------

def plain_history(body: dict) -> list[dict]:
    """Client conversation as plain text messages (tool blocks dropped) for the import into a CarlEgid chat."""
    history = []
    system = system_text(body.get("system"))
    if system:
        history.append({"role": "system", "content": system})
    for message in body.get("messages") or []:
        text = "\n".join(block.get("text", "") for block in blocks_of(message.get("content")) if block.get("type") == "text")
        history.append({"role": message.get("role"), "content": text})
    return history


async def run_agent(body: dict, request: Request, services: CompatApi, runner: ChatRunner):
    history = plain_history(body)
    if history[-1].get("role") != "user" or not history[-1].get("content"):
        raise HTTPException(status_code=400, detail=msg("The last message must be from the user"))
    thinking = body.get("thinking") or {}
    suggested = "deep" if isinstance(thinking, dict) and thinking.get("type") == "enabled" else "normal"
    turn = agent_turn(services, request, history, requested_effort(request, suggested))
    validate_turn(runner, turn)
    message_id = f"msg_{new_id()}"
    input_tokens = estimate_text_tokens(history[-1]["content"])

    if not body.get("stream"):
        text = "".join([piece async for piece in agent_text_events(services, runner, turn)])
        return message_envelope(message_id, AGENT_MODEL_ID, [{"type": "text", "text": text}], "end_turn",
                                usage(input_tokens, estimate_text_tokens(text)))

    async def text_fragments():
        written = 0
        async for piece in agent_text_events(services, runner, turn):
            written += len(piece)
            yield {"text": piece}
        yield {"done": {"input_tokens": input_tokens, "output_tokens": int(written / CHARS_PER_TOKEN), "done_reason": "stop"}}

    return StreamingResponse(stream_events(text_fragments(), message_id, AGENT_MODEL_ID, input_tokens),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
