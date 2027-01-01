"""
The OpenAI chat-completions wire format of a remote endpoint, from and to CarlEgid's (Ollama-shaped) messages.

The conversion is the one of the llama.cpp backend (engine/llm/backends/llamacpp/openai_bridge.py: tool calls get
"call_<n>" ids in order, tool results refer to them, the SSE stream is mapped back by StreamMapper), so a request
is a deterministic function of the messages: every step of a turn is a prefix extension of the previous request
(the prompt-cache contract; providers cache prefixes by themselves, no provider-specific hint is sent). Only the
options of the OpenAI API are sent: llama-server's extras (cache_prompt, top_k, repeat_penalty...) and num_ctx are
not, and `think` has no portable equivalent: a remote provider gets no reasoning field. A server on this computer
(local_server.py) gets the request's `think` in the fields it reads (reasoning_fields, Endpoint.reasoning):

  think    colibrì (EFFORT_FIELD)                       vLLM (TEMPLATE_SWITCH)
  None     nothing (the server's default)               nothing (the server's default)
  False    enable_thinking: false                       chat_template_kwargs: {enable_thinking: false}
  True     reasoning_effort: the turn's effort          chat_template_kwargs: {enable_thinking: true}
           (fast low, normal medium, deep / heavy high)

Strata (EFFORT_LEVEL) reads only `reasoning_effort`: "none" when think is False, the turn's effort when it is True,
nothing when it is None.
"""

from __future__ import annotations

from typing import Any

from engine.llm.backends.llamacpp.openai_bridge import REASONING, StreamMapper, _ollama_tool_calls, openai_payload
from engine.llm.backends.openai_compatible.endpoints import EFFORT_FIELD, EFFORT_LEVEL, TEMPLATE_SWITCH

# CarlEgid option -> OpenAI field (the rest is dropped)
OPTIONS = {"temperature": "temperature", "top_p": "top_p", "presence_penalty": "presence_penalty",
           "frequency_penalty": "frequency_penalty", "seed": "seed", "stop": "stop"}
LLAMA_ONLY = ("cache_prompt", "chat_template_kwargs")
CONTEXT_KEYS = ("context_length", "context_window", "max_context_length", "max_model_len", "max_input_tokens")
IMAGE_TYPES = (("/9j/", "image/jpeg"), ("iVBOR", "image/png"), ("R0lG", "image/gif"), ("UklG", "image/webp"))
# The turn's effort (CarlEgid's names, Claude's too: engine/agents/strategy/effort_names.py) -> reasoning_effort
EFFORT_LEVELS = {"fast": "low", "normal": "medium", "deep": "high", "heavy": "high",
                 "low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}
DEFAULT_LEVEL = "medium"                  # no turn or "auto": the effort a turn has by default (normal)


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #

def _image_part(data: str) -> dict[str, Any]:
    mime = next((kind for prefix, kind in IMAGE_TYPES if data.startswith(prefix)), "image/png")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}


def _with_images(original: list[dict], converted: list[dict]) -> list[dict]:
    """User messages with images as content parts (only for an endpoint marked vision; same order as converted)."""
    if not any(m.get("images") for m in original):
        return converted
    users = iter(m for m in original if m.get("role", "user") not in ("assistant", "tool"))
    out = []
    for message in converted:
        if message["role"] not in ("assistant", "tool"):
            source = next(users, {})
            if source.get("images"):
                content = message.get("content")        # a list already: native audio parts (audio_input.py)
                head = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
                message = {**message, "content": [*head, *(_image_part(str(image)) for image in source["images"])]}
        out.append(message)
    return out


def reasoning_level(effort: str | None) -> str:
    """reasoning_effort of a turn's effort: low / medium / high (anything unknown: medium, the normal effort's)."""
    return EFFORT_LEVELS.get(str(effort or "").strip().lower(), DEFAULT_LEVEL)


def reasoning_fields(style: str, think: bool | None, effort: str | None = None) -> dict[str, Any]:
    """The request fields that carry `think` to a server of this `style` (Endpoint.reasoning; see the table above).
    {} without a style (a remote provider) or without a choice (think None)."""
    if think is None or not style:
        return {}
    if style == EFFORT_FIELD:
        return {"reasoning_effort": reasoning_level(effort)} if think else {"enable_thinking": False}
    if style == TEMPLATE_SWITCH:
        return {"chat_template_kwargs": {"enable_thinking": bool(think)}}
    if style == EFFORT_LEVEL:
        return {"reasoning_effort": reasoning_level(effort) if think else "none"}
    return {}


def request_payload(model: str, messages: list[dict], tools: list[dict] | None, options: dict | None, *,
                    stream: bool, format: dict | str | None = None, vision: bool = False,
                    think: bool | None = None, reasoning: str = "", effort: str | None = None) -> dict[str, Any]:
    """reasoning: the endpoint's style (Endpoint.reasoning, "" = no reasoning field: remote providers); think and
    effort: the request's flag and the turn's effort, carried by reasoning_fields."""
    payload = openai_payload(model, messages, tools, None, None, stream, format)
    for name in LLAMA_ONLY:
        payload.pop(name, None)
    # the tool name llama-server reads on a tool result is not part of OpenAI's tool message
    payload["messages"] = [{k: v for k, v in m.items() if k != "name"} if m["role"] == "tool" else m
                           for m in payload["messages"]]
    # a preserved reasoning stays on this computer's servers: remote APIs may refuse the field (some reject it outright)
    payload["messages"] = [{k: v for k, v in m.items() if k != REASONING} if REASONING in m else m
                           for m in payload["messages"]]
    if vision:
        payload["messages"] = _with_images(messages, payload["messages"])
    for name, value in (options or {}).items():
        if name == "num_predict":
            if isinstance(value, int) and value > 0:
                payload["max_tokens"] = value
        elif name in OPTIONS and value is not None:
            payload[OPTIONS[name]] = value
    payload.update(reasoning_fields(reasoning, think, effort))
    return payload


# --------------------------------------------------------------------------- #
# Answers
# --------------------------------------------------------------------------- #

def normalised_chunk(chunk: dict) -> dict:
    """OpenRouter-style "reasoning" deltas as "reasoning_content" (DeepSeek, vLLM), which StreamMapper reads."""
    for choice in chunk.get("choices") or []:
        delta = choice.get("delta") or {}
        if delta.get("reasoning") and not delta.get("reasoning_content"):
            delta["reasoning_content"] = delta["reasoning"]
    return chunk


def usage_fields(usage: dict | None) -> dict[str, int]:
    """The cached share of the prompt when the provider reports it (prompt_tokens_details.cached_tokens)."""
    details = (usage or {}).get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    return {"prompt_cached_tokens": int(cached)} if isinstance(cached, (int, float)) else {}


def answer_message(body: dict) -> dict[str, Any]:
    """A non-streamed answer as OllamaClient.chat's `message`."""
    choice = (body.get("choices") or [{}])[0].get("message") or {}
    message: dict[str, Any] = {"role": "assistant", "content": choice.get("content") or ""}
    thinking = choice.get("reasoning_content") or choice.get("reasoning")
    if thinking:
        message["thinking"] = thinking
    if choice.get("tool_calls"):
        message["tool_calls"] = _ollama_tool_calls(choice["tool_calls"])
    return message


def listed_models(body: Any) -> list[tuple[str, int | None]]:
    """GET /models: [(id, context window or None)] (OpenAI {"data": [...]}, or a bare list)."""
    items = body.get("data") if isinstance(body, dict) else body
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        context = next((item[key] for key in CONTEXT_KEYS if isinstance(item.get(key), int) and item[key] > 0), None)
        top = item.get("top_provider")
        if context is None and isinstance(top, dict) and isinstance(top.get("context_length"), int):
            context = top["context_length"]
        found.append((str(item["id"]), context))
    return found


__all__ = ["EFFORT_LEVELS", "OPTIONS", "StreamMapper", "answer_message", "listed_models", "normalised_chunk",
           "reasoning_fields", "reasoning_level", "request_payload", "usage_fields"]
