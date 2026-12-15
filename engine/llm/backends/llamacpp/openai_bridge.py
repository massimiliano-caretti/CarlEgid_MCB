"""Ollama-style messages to the OpenAI API of llama-server and its stream back."""

from __future__ import annotations

import json
from typing import Any



from engine.llm.backends.llamacpp.server_args import OPTION_NAMES
from engine.llm.backends.schema_subset import LLAMACPP, provider_tools
from engine.llm.context.audio_input import with_audio

# A later system message told to a template that allows one system message only, at the start (the Qwen 3.5+
# templates raise "System message must be at the beginning"): the note reaches the model as a user-side note
LATER_SYSTEM = "[System note]\n"
REASONING = "reasoning_content"                        # an assistant message's reasoning in llama-server's API
# ---------------------------------------------------------------------------
# Ollama <-> OpenAI format
# ---------------------------------------------------------------------------

# The first bytes of the image formats llama-server's projector reads (Ollama sends bare base64, OpenAI a data URL)
IMAGE_MAGIC = (("iVBOR", "image/png"), ("/9j/", "image/jpeg"), ("UklGR", "image/webp"), ("R0lGOD", "image/gif"))


def image_parts(text: str, images: list) -> list[dict]:
    """A user message with images as OpenAI content parts: its text, then each image as a data URL."""
    parts: list[dict] = [{"type": "text", "text": text}] if text else []
    for image in images:
        data = str(image)
        if not data.startswith("data:"):
            kind = next((mime for magic, mime in IMAGE_MAGIC if data.startswith(magic)), "image/png")
            data = f"data:{kind};base64,{data}"
        parts.append({"type": "image_url", "image_url": {"url": data}})
    return parts


def to_openai_messages(messages: list[dict], images: bool = False) -> list[dict]:
    """
    Ollama chat messages -> OpenAI messages (tool calls get ids, tool results refer to them in order). images: the
    server reads images (a local model's projector, switches.py): a message's images become content parts; without
    it they are left out, as before.
    """
    converted: list[dict] = []
    pending: list[str] = []
    counter = 0
    for message in messages:
        role = message.get("role", "user")
        if role == "assistant":
            item: dict[str, Any] = {"role": "assistant", "content": message.get("content") or ""}
            if message.get("thinking"):                # a preserved reasoning (UNS-13): llama-server's own field
                item[REASONING] = message["thinking"]
            calls = []
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                counter += 1
                call_id = call.get("id") or f"call_{counter}"
                arguments = function.get("arguments", {})
                calls.append({"id": call_id, "type": "function", "function": {
                    "name": function.get("name", ""),
                    "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)}})
            if calls:
                item["tool_calls"] = calls
                pending = [c["id"] for c in calls]
            converted.append(item)
        elif role == "tool":
            if pending:
                call_id = pending.pop(0)
            else:
                counter += 1
                call_id = f"call_{counter}"
            item = {"role": "tool", "tool_call_id": call_id, "content": message.get("content") or ""}
            if message.get("tool_name"):
                item["name"] = message["tool_name"]
            converted.append(item)
        elif images and message.get("images"):
            converted.append({"role": role, "content": image_parts(message.get("content") or "", message["images"])})
        else:
            converted.append({"role": role, "content": message.get("content") or ""})
    return with_audio(messages, converted)             # audio.native_input (off: unchanged)


def one_leading_system(messages: list[dict]) -> list[dict]:
    """The leading system messages joined into one, every later one turned into a user-side note: the same text,
    in the same place, for templates that accept a single system message at the start. Deterministic, so the
    prompt prefix stays the same from one request to the next."""
    folded: list[dict] = []
    for message in messages:
        if message.get("role") != "system":
            folded.append(message)
        elif all(item.get("role") == "system" for item in folded):
            if folded:
                folded[0] = {**folded[0], "content": f"{folded[0].get('content') or ''}\n\n{message.get('content') or ''}"}
            else:
                folded.append(message)
        else:
            folded.append({"role": "user", "content": LATER_SYSTEM + (message.get("content") or "")})
    return folded


def openai_payload(model: str, messages: list[dict], tools: list[dict] | None, think: bool | None,
                   options: dict | None, stream: bool, format: dict | str | None = None,
                   single_system: bool = False, images: bool = False) -> dict[str, Any]:
    """single_system: CarlEgid's own llama-server (its GGUF's template may accept one leading system message only);
    images: it loaded a projector (to_openai_messages)."""
    converted = to_openai_messages(messages, images)
    payload: dict[str, Any] = {"model": model, "messages": one_leading_system(converted) if single_system else converted,
                               "stream": stream, "cache_prompt": True}
    if stream:
        payload["stream_options"] = {"include_usage": True}
    if tools:
        # llama-server shows the tools JSON to the chat template as is: every keyword kept (schema_subset.py logs the
        # ones its tool-call grammar does not enforce); the same list
        payload["tools"] = provider_tools(tools, LLAMACPP)
    if isinstance(format, dict):                       # Ollama `format` (JSON schema) -> llama-server constraint
        payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": format}}
    elif format == "json":
        payload["response_format"] = {"type": "json_object"}
    if think is not None:
        payload["chat_template_kwargs"] = {"enable_thinking": bool(think)}
    if any(REASONING in item for item in converted):
        # templates that can show the earlier reasoning do so only when asked (the others ignore the flag)
        payload["chat_template_kwargs"] = {**payload.get("chat_template_kwargs", {}), "preserve_thinking": True}
    for name, value in (options or {}).items():
        if name == "num_predict":
            if isinstance(value, int) and value > 0:
                payload["max_tokens"] = value
        elif name in OPTION_NAMES:
            payload[OPTION_NAMES[name]] = value
    return payload


def _ollama_tool_calls(calls: list[dict]) -> list[dict]:
    mapped = []
    for call in calls:
        function = call.get("function") or {}
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError:
                pass                                   # kept as text: the agent loop repairs it
        if function.get("name"):
            mapped.append({"function": {"name": function["name"], "arguments": arguments}})
    return mapped


class StreamMapper:
    """Turns llama-server's OpenAI SSE chunks into Ollama /api/chat stream chunks. A tool call's argument fragments
    also come as they stream, in message["tool_call_delta"] = [{"index", "name", "arguments"}] (a chunk with no
    content: the whole call stays in the final chunk, as before)."""

    def __init__(self, model: str):
        self._model = model
        self._calls: dict[int, dict] = {}
        self._finish: str | None = None
        self._usage: dict = {}
        self._timings: dict = {}

    def feed(self, chunk: dict) -> list[dict]:
        if chunk.get("error"):
            error = chunk["error"]
            raise RuntimeError(error.get("message") if isinstance(error, dict) else str(error))
        if chunk.get("usage"):
            self._usage = chunk["usage"]
        if chunk.get("timings"):
            self._timings = chunk["timings"]
        out = []
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            message: dict[str, Any] = {"role": "assistant", "content": delta.get("content") or ""}
            if delta.get("reasoning_content"):
                message["thinking"] = delta["reasoning_content"]
            progress = []                   # the call's fragments as they come (the artifact's live preview)
            for call in delta.get("tool_calls") or []:
                index = call.get("index", len(self._calls))
                slot = self._calls.setdefault(index, {"name": "", "arguments": ""})
                function = call.get("function") or {}
                slot["name"] += function.get("name") or ""
                slot["arguments"] += function.get("arguments") or ""
                if function.get("arguments"):
                    progress.append({"index": index, "name": slot["name"], "arguments": function["arguments"]})
            if progress:
                message["tool_call_delta"] = progress
            if choice.get("finish_reason"):
                self._finish = choice["finish_reason"]
            if message["content"] or message.get("thinking") or progress:
                out.append({"model": self._model, "message": message, "done": False})
        return out

    @property
    def timings(self) -> dict:
        """llama-server's own timings of the request (prompt_n / prompt_ms / predicted_n / predicted_ms ...)."""
        return dict(self._timings)

    def final(self) -> dict:
        calls = [{"function": slot} for _, slot in sorted(self._calls.items())]
        message: dict[str, Any] = {"role": "assistant", "content": ""}
        if calls:
            message["tool_calls"] = _ollama_tool_calls(calls)
        final = {
            "model": self._model, "message": message, "done": True,
            "done_reason": "stop" if self._finish in (None, "tool_calls") else self._finish,
            "prompt_eval_count": self._usage.get("prompt_tokens") or self._prompt_total() or 0,
            "eval_count": self._usage.get("completion_tokens") or self._timings.get("predicted_n") or 0,
        }
        final.update(self.durations())
        return final

    def _prompt_total(self) -> int | None:
        """The whole prompt (Ollama's prompt_eval_count): llama-server's prompt_n counts only the uncached part."""
        new, cached = self._timings.get("prompt_n"), self._timings.get("cache_n")
        return int(new) + int(cached or 0) if isinstance(new, (int, float)) else None

    def durations(self) -> dict:
        """
        llama-server's timings in Ollama's fields (P1-7: before, the final chunk dropped them, so slow mode, the
        speed store and the prefill tracker saw nothing on llama.cpp). Milliseconds -> nanoseconds; a value the
        server did not send is ABSENT, never 0. prompt_new_tokens / prompt_cached_tokens: llama-server says exactly
        what it read and what its cache held (Ollama does not: engine/llm/residency/prefill_cache.py infers it);
        draft_tokens / draft_accepted_tokens: its speculative drafts.
        """
        out: dict[str, int] = {}
        timings = self._timings
        for source, target in (("prompt_ms", "prompt_eval_duration"), ("predicted_ms", "eval_duration")):
            if isinstance(timings.get(source), (int, float)) and timings[source] >= 0:
                out[target] = int(timings[source] * 1_000_000)
        if "prompt_eval_duration" in out and "eval_duration" in out:
            out["total_duration"] = out["prompt_eval_duration"] + out["eval_duration"]
        if isinstance(timings.get("prompt_n"), (int, float)):
            out["prompt_new_tokens"] = int(timings["prompt_n"])
        if isinstance(timings.get("cache_n"), (int, float)):
            out["prompt_cached_tokens"] = int(timings["cache_n"])
        for source, target in (("draft_n", "draft_tokens"), ("draft_n_accepted", "draft_accepted_tokens")):
            if isinstance(timings.get(source), (int, float)):     # speculative decoding: drafted / kept (metrics)
                out[target] = int(timings[source])
        return out
