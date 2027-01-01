"""
Anthropic's Messages API wire format (UNS-27, the panel's "anthropic" connection), from and to CarlEgid's Ollama-shaped
messages. Raw HTTP through the same httpx client as the other endpoints: the Anthropic SDK is not installed and
CarlEgid installs nothing.

Requests (request_payload) are a deterministic function of the messages, so each step of a turn extends the previous
request (prompt caching: one automatic `cache_control` breakpoint, cache reads reported as prompt_cached_tokens):

  - the leading system messages become `system`; a later one a user-side note (llamacpp/openai_bridge.py);
  - tool calls become tool_use blocks with the "call_<n>" ids of to_openai_messages, tool results tool_result blocks,
    consecutive results in ONE user message; same-role neighbours are merged (the API wants them alternating);
  - images as base64 image blocks; tools as {name, description, input_schema} with names the API accepts (mapped back
    in the answer);
  - CarlEgid's preserved reasoning is never sent (UNS-13: reasoning stays on this computer's servers). The provider's
    OWN signed thinking blocks of a tool step are kept in memory (ThinkingBlocks) and given back with that step, as the
    API asks, so a tool loop keeps its reasoning; they are never written anywhere;
  - no temperature / top_p / top_k (refused by the current models), no `thinking` field (each model's own default);
    max_tokens from num_predict, else the model's listed output cap, else 32000 streamed / 16000 whole.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from typing import Any

from engine.llm.backends.llamacpp.openai_bridge import IMAGE_MAGIC, one_leading_system, to_openai_messages

VERSION = "2023-06-01"                    # the anthropic-version header
STREAM_MAX_TOKENS, WHOLE_MAX_TOKENS = 32000, 16000
TOOL_NAME = re.compile(r"[^a-zA-Z0-9_-]")
THINKING_TYPES = ("thinking", "redacted_thinking")
KEEP_STEPS = 256                          # signed thinking blocks kept for this many tool steps (memory only)


def headers(key: str) -> dict[str, str]:
    return {"x-api-key": key, "anthropic-version": VERSION} if key else {"anthropic-version": VERSION}


# --------------------------------------------------------------------------- #
# The provider's thinking blocks of a tool step (memory only)
# --------------------------------------------------------------------------- #

def _anchor(messages: list[dict]) -> str:
    """The conversation's first user text: the same in every request of one chat."""
    first = next((m for m in messages if m.get("role", "user") == "user"), {})
    return str(first.get("content") or "")[:2000]


def step_key(messages: list[dict], index: int, calls: list[dict]) -> str:
    """
    One assistant tool step: the chat (its first user text), its place (the index among the assistant messages) and
    its tool calls (names and arguments). Text is left out: CarlEgid may tidy an answer's text before sending it back.
    A block given to the wrong chat is dropped by the API, unbilled (it reads only its own conversation's blocks).
    """
    shaped = [[(call.get("function") or {}).get("name", ""), (call.get("function") or {}).get("arguments", {})]
              for call in calls or []]
    text = json.dumps([_anchor(messages), int(index), shaped], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def next_step_key(messages: list[dict], calls: list[dict]) -> str:
    """The key of the answer to this request (the next assistant message)."""
    return step_key(messages, sum(1 for m in messages if m.get("role") == "assistant"), calls)


class ThinkingBlocks:
    def __init__(self, keep: int = KEEP_STEPS):
        self._steps: OrderedDict[str, list[dict]] = OrderedDict()
        self._keep = keep

    def put(self, key: str, blocks: list[dict]) -> None:
        if blocks:
            self._steps[key] = blocks
            self._steps.move_to_end(key)
            while len(self._steps) > self._keep:
                self._steps.popitem(last=False)

    def get(self, key: str) -> list[dict]:
        return list(self._steps.get(key) or [])


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #

def tool_name(name: str) -> str:
    return TOOL_NAME.sub("_", str(name or ""))[:128] or "tool"


def _image(data: str) -> dict:
    data = str(data)
    if data.startswith("data:"):
        head, _, data = data.partition(",")
        mime = head[5:].split(";")[0] or "image/png"
    else:
        mime = next((kind for magic, kind in IMAGE_MAGIC if data.startswith(magic)), "image/png")
    return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}


def _text(text: Any) -> list[dict]:
    return [{"type": "text", "text": str(text)}] if str(text or "").strip() else []


def _arguments(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value) if str(value or "").strip() else {}
    except (TypeError, ValueError):
        return {"input": str(value)}
    return parsed if isinstance(parsed, dict) else {"input": parsed}


def _blocks(message: dict, key: str, thinking: ThinkingBlocks | None) -> list[dict]:
    role, content = message["role"], message.get("content")
    if role == "tool":
        return [{"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": str(content or "")}]
    if role == "assistant":
        calls = message.get("tool_calls") or []
        blocks = thinking.get(key) if thinking is not None and calls and key else []
        blocks += _text(content)
        blocks += [{"type": "tool_use", "id": call["id"], "name": tool_name(call["function"]["name"]),
                    "input": _arguments(call["function"].get("arguments"))} for call in calls]
        return blocks
    if isinstance(content, list):                       # text and image parts
        return [block for part in content for block in
                (_text(part.get("text")) if part.get("type") == "text" else [_image(part["image_url"]["url"])])]
    return _text(content)


def to_anthropic(messages: list[dict], thinking: ThinkingBlocks | None = None,
                 vision: bool = True) -> tuple[list[dict], list[dict]]:
    """(system blocks, messages) of the Messages API (see the module docstring)."""
    converted = one_leading_system(to_openai_messages(messages, images=vision))
    originals = [m for m in messages if m.get("role") == "assistant"]
    system: list[dict] = []
    if converted and converted[0]["role"] == "system":
        system = _text(converted.pop(0).get("content"))
    out: list[dict] = []
    index = 0
    for message in converted:
        key = ""
        if message["role"] == "assistant":
            original = originals[index] if index < len(originals) else {}
            key = step_key(messages, index, original.get("tool_calls") or []) if original.get("tool_calls") else ""
            index += 1
        role = "assistant" if message["role"] == "assistant" else "user"
        blocks = _blocks(message, key, thinking)
        if not blocks:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += blocks
        else:
            out.append({"role": role, "content": blocks})
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(conversation start)"}]})
    return system, out


def _tools(tools: list[dict] | None) -> list[dict]:
    found = []
    for tool in tools or []:
        function = tool.get("function") or tool
        if function.get("name"):
            found.append({"name": tool_name(function["name"]), "description": str(function.get("description") or ""),
                          "input_schema": function.get("parameters") or {"type": "object", "properties": {}}})
    return found


def request_payload(model: str, messages: list[dict], tools: list[dict] | None, options: dict | None, *,
                    stream: bool, format: dict | str | None = None, vision: bool = True, output_cap: int | None = None,
                    thinking: ThinkingBlocks | None = None) -> dict[str, Any]:
    system, converted = to_anthropic(messages, thinking, vision)
    options = options or {}
    wanted = options.get("num_predict")
    default = STREAM_MAX_TOKENS if stream else WHOLE_MAX_TOKENS
    maximum = wanted if isinstance(wanted, int) and wanted > 0 else default
    if output_cap:
        maximum = min(maximum, int(output_cap))
    payload: dict[str, Any] = {"model": model, "max_tokens": maximum, "messages": converted,
                               "cache_control": {"type": "ephemeral"}}
    if system:
        payload["system"] = system
    if tools:
        payload["tools"] = _tools(tools)
    if stream:
        payload["stream"] = True
    stop = options.get("stop")
    if stop:
        payload["stop_sequences"] = [stop] if isinstance(stop, str) else [str(item) for item in stop]
    if isinstance(format, dict):
        payload["output_config"] = {"format": {"type": "json_schema", "schema": format}}
    return payload


# --------------------------------------------------------------------------- #
# Answers
# --------------------------------------------------------------------------- #

def _done_reason(stop: str | None) -> str:
    return "length" if stop == "max_tokens" else ("stop" if stop in (None, "end_turn", "tool_use", "stop_sequence")
                                                  else str(stop))


def _usage(usage: dict) -> dict[str, int]:
    read = int(usage.get("cache_read_input_tokens") or 0)
    prompt = int(usage.get("input_tokens") or 0) + read + int(usage.get("cache_creation_input_tokens") or 0)
    found = {"prompt_eval_count": prompt, "prompt_cached_tokens": read} if usage else {}
    if "output_tokens" in usage:
        found["eval_count"] = int(usage.get("output_tokens") or 0)
    return found


class StreamMapper:
    """Messages API SSE events -> Ollama /api/chat stream chunks; tool names mapped back to CarlEgid's."""

    def __init__(self, model: str, names: dict[str, str] | None = None):
        self._model, self._names = model, names or {}
        self._blocks: dict[int, dict] = {}
        self._usage: dict = {}
        self._stop: str | None = None

    def feed(self, event: dict) -> list[dict]:
        kind = event.get("type")
        if kind == "error":
            error = event.get("error") or {}
            raise RuntimeError(error.get("message") if isinstance(error, dict) else str(error))
        if kind == "message_start":
            self._usage.update((event.get("message") or {}).get("usage") or {})
        elif kind == "content_block_start":
            self._blocks[event.get("index", len(self._blocks))] = dict(event.get("content_block") or {})
        elif kind == "content_block_delta":
            index = event.get("index", 0)
            return self._delta(self._blocks.setdefault(index, {"type": "text"}), event.get("delta") or {}, index)
        elif kind == "message_delta":
            self._stop = (event.get("delta") or {}).get("stop_reason") or self._stop
            self._usage.update(event.get("usage") or {})
        return []

    def _delta(self, block: dict, delta: dict, index: int = 0) -> list[dict]:
        kind = delta.get("type")
        if kind == "text_delta":
            return [self._piece(content=delta.get("text") or "")] if delta.get("text") else []
        if kind == "thinking_delta":
            block["thinking"] = block.get("thinking", "") + (delta.get("thinking") or "")
            return [self._piece(thinking=delta.get("thinking") or "")] if delta.get("thinking") else []
        if kind == "signature_delta":
            block["signature"] = block.get("signature", "") + (delta.get("signature") or "")
        elif kind == "input_json_delta":
            block["partial"] = block.get("partial", "") + (delta.get("partial_json") or "")
            if delta.get("partial_json"):      # the call as it streams (the artifact's live preview, draft_stream.py)
                piece = self._piece()
                piece["message"]["tool_call_delta"] = [{"index": index, "arguments": delta["partial_json"],
                                                        "name": self._names.get(block.get("name"), block.get("name"))}]
                return [piece]
        return []

    def _piece(self, content: str = "", thinking: str = "") -> dict:
        message: dict[str, Any] = {"role": "assistant", "content": content}
        if thinking:
            message["thinking"] = thinking
        return {"model": self._model, "message": message, "done": False}

    def tool_calls(self) -> list[dict]:
        calls = []
        for _, block in sorted(self._blocks.items()):
            if block.get("type") == "tool_use":
                arguments = _arguments(block["partial"]) if block.get("partial") else block.get("input") or {}
                calls.append({"function": {"name": self._names.get(block.get("name"), block.get("name")),
                                           "arguments": arguments}})
        return calls

    def thinking_blocks(self) -> list[dict]:
        """The provider's signed thinking blocks, as the API wants them back (empty text allowed with a signature)."""
        found = []
        for _, block in sorted(self._blocks.items()):
            if block.get("type") == "thinking" and block.get("signature"):
                found.append({"type": "thinking", "thinking": block.get("thinking", ""),
                              "signature": block["signature"]})
            elif block.get("type") == "redacted_thinking" and block.get("data"):
                found.append({"type": "redacted_thinking", "data": block["data"]})
        return found

    def final(self) -> dict:
        message: dict[str, Any] = {"role": "assistant", "content": ""}
        calls = self.tool_calls()
        if calls:
            message["tool_calls"] = calls
        return {"model": self._model, "message": message, "done": True, "done_reason": _done_reason(self._stop),
                "prompt_eval_count": 0, "eval_count": 0, **_usage(self._usage)}


def answer(model: str, body: dict, names: dict[str, str] | None = None) -> tuple[dict, list[dict], str]:
    """A whole answer: (OllamaClient.chat's `message`, the signed thinking blocks, the done reason) + usage via mapper."""
    mapper = StreamMapper(model, names)
    mapper.feed({"type": "message_start", "message": {"usage": body.get("usage") or {}}})
    text, thoughts = [], []
    for index, block in enumerate(body.get("content") or []):
        mapper._blocks[index] = dict(block)
        if block.get("type") == "text":
            text.append(block.get("text") or "")
        elif block.get("type") == "thinking" and block.get("thinking"):
            thoughts.append(block["thinking"])
    mapper.feed({"type": "message_delta", "delta": {"stop_reason": body.get("stop_reason")}})
    message: dict[str, Any] = {"role": "assistant", "content": "".join(text)}
    if thoughts:
        message["thinking"] = "".join(thoughts)
    if mapper.tool_calls():
        message["tool_calls"] = mapper.tool_calls()
    return message, mapper.thinking_blocks(), _done_reason(body.get("stop_reason"))


def tool_names(tools: list[dict] | None) -> dict[str, str]:
    """API name -> CarlEgid's name of each tool sent."""
    names = {}
    for tool in tools or []:
        name = str((tool.get("function") or tool).get("name") or "")
        if name:
            names[tool_name(name)] = name
    return names


def listed_models(body: Any) -> list[tuple[str, int | None, int | None]]:
    """GET /v1/models: [(id, max_input_tokens, max_tokens)] (the context window and the output cap when listed)."""
    found = []
    for item in (body.get("data") if isinstance(body, dict) else None) or []:
        if isinstance(item, dict) and item.get("id"):
            context, output = item.get("max_input_tokens"), item.get("max_tokens")
            found.append((str(item["id"]), context if isinstance(context, int) and context > 0 else None,
                          output if isinstance(output, int) and output > 0 else None))
    return found


__all__ = ["STREAM_MAX_TOKENS", "StreamMapper", "ThinkingBlocks", "VERSION", "WHOLE_MAX_TOKENS", "answer", "headers",
           "listed_models", "next_step_key", "request_payload", "step_key", "to_anthropic", "tool_name", "tool_names"]
