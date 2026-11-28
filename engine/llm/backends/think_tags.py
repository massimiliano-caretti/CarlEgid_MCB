"""
Reasoning written inside the answer as <think>...</think>: moved to the thinking field.

Live 2026-10-24 (chat 00000000, lfm2.5:8b on Ollama 0.40.2, think false): every answer began with an English
"<think>We need to respond in Italian...</think>" in the CONTENT, then the Italian answer. The person saw an English
answer with an Italian line at the end, and the saved message carried the reasoning back into every later prompt.
Ollama separates the reasoning only when its parser is asked to (think true) and the model reasons anyway.

ThinkSplitter.feed(text) -> (thinking, content) on streamed pieces; flush() at the end. Only a block that OPENS the
answer (after blank space) is reasoning: a "<think>" later in the text (code, a quotation) stays content. A tag cut
across pieces is held back until it is complete, never shown half.
split_chunk(splitter, chunk): the same on an Ollama /api/chat chunk (message.content / message.thinking), flushed on
the done chunk; split_message(message): a whole answer.

THE REASONING NEVER WRITTEN (measured 2026-10-28, lfm2.5:8b, Ollama 0.40.8, think false): the model reasons anyway,
296 tokens in 7.7 s for a two-sentence answer (1 000-1 800 tokens, 25-46 s, for a line of a talk with her friend); with
the answer begun as an empty reasoning block ("<think>\n</think>\n" as a final assistant message, which Ollama
continues) it answers at once: 41-56 tokens in about 1 s, the same answer. learn() marks a model seen reasoning in its
content with think false; closed() then begins its answers so, only on a call with no tools and no format (with tools
the model, measured, stops calling them and answers in English; a format constrains the first token).
"""

from __future__ import annotations

from typing import Any

OPEN, CLOSE = "<think>", "</think>"
CLOSED = {"role": "assistant", "content": f"{OPEN}\n{CLOSE}\n"}
TEXT_TOOLS = "<tool_call>"                           # agents/loop/common.py TEXT_TOOLS_NOTE: tools written as text
_REASONS_ANYWAY: set[str] = set()                    # models seen writing "<think>" in the content with think false


def learn(model: str, think: bool | None, content: str) -> None:
    if think is False and str(content or "").lstrip().startswith(OPEN):
        _REASONS_ANYWAY.add(model)


def closed(model: str, messages: list[dict], tools: Any, think: bool | None, format: Any = None) -> list[dict]:
    """The messages, with the answer begun by an empty reasoning block when this model reasons anyway (see above)."""
    if think is not False or tools or format is not None or model not in _REASONS_ANYWAY or not messages \
            or messages[-1].get("role") == "assistant":
        return messages
    if any(TEXT_TOOLS in str(message.get("content") or "") for message in messages):
        return messages                               # tools described in the text (agent text-tools fallback): the
    return [*messages, CLOSED]                        # calls are written as text, as with native tools: no prefill


class ThinkSplitter:
    def __init__(self, model: str = "", think: bool | None = None):
        self.state = "start"                          # start (undecided) | inside | after (blank space) | outside
        self.buffer = ""
        # a stream teaches learn() too (review 2026-10-28: only chat() did, so a streamed chat never had the prefill)
        self.model, self.think = model, think

    def feed(self, text: str) -> tuple[str, str]:
        if self.state == "outside":
            return "", text
        if self.state == "after":                     # the blank space between "</think>" and the answer
            text = text.lstrip()
            self.state = "outside" if text else "after"
            return "", text
        self.buffer += text
        if self.state == "start":
            head = self.buffer.lstrip()
            if not head or (len(head) < len(OPEN) and OPEN.startswith(head)):
                return "", ""                         # blank space or a tag still arriving
            if not head.startswith(OPEN):
                self.state, out, self.buffer = "outside", self.buffer, ""
                return "", out
            self.state, self.buffer = "inside", head[len(OPEN):]
            if self.model:
                learn(self.model, self.think, OPEN)
        end = self.buffer.find(CLOSE)
        if end >= 0:
            thinking, rest = self.buffer[:end], self.buffer[end + len(CLOSE):].lstrip()
            self.state, self.buffer = "outside" if rest else "after", ""
            return thinking, rest
        keep = next((n for n in range(len(CLOSE) - 1, 0, -1) if self.buffer.endswith(CLOSE[:n])), 0)
        thinking, self.buffer = self.buffer[:len(self.buffer) - keep], self.buffer[len(self.buffer) - keep:]
        return thinking, ""

    def flush(self) -> tuple[str, str]:
        state, rest, self.buffer = self.state, self.buffer, ""
        self.state = "outside"
        return (rest, "") if state == "inside" else ("", rest)


def _apply(message: dict, thinking: str, content: str) -> None:
    message["content"] = content
    if thinking:
        message["thinking"] = (message.get("thinking") or "") + thinking


def split_chunk(splitter: ThinkSplitter, chunk: dict[str, Any]) -> dict[str, Any]:
    message = chunk.get("message")
    if not isinstance(message, dict):
        return chunk
    thinking, content = splitter.feed(message.get("content") or "")
    if chunk.get("done"):
        rest_thinking, rest_content = splitter.flush()
        thinking, content = thinking + rest_thinking, content + rest_content
    if thinking or content != (message.get("content") or ""):
        _apply(message, thinking, content)
    return chunk


def split_message(message: dict[str, Any]) -> dict[str, Any]:
    if isinstance(message, dict) and OPEN in (message.get("content") or ""):
        splitter = ThinkSplitter()
        thinking, content = splitter.feed(message["content"])
        rest_thinking, rest_content = splitter.flush()
        _apply(message, thinking + rest_thinking, content + rest_content)
    return message


__all__ = ["ThinkSplitter", "split_chunk", "split_message"]
