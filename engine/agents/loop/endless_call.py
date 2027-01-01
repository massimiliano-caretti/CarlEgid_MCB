"""
A tool call the model never stops writing (agent.step_output_ceiling, on for the local models).

Trial 2026-12-31, "a very small game" on qwen3.5:9b: one call was still being written after 12,506 tokens and 9 minutes,
when the turn's time ended. Nothing showed it: the text of a call is not part of the answer, so the repetition guard of
the answer never sees it, and a chat without a deadline has no output cap (step_output_cap.py). It could have gone on
to the end of the context: 26,000 tokens, about 20 minutes.

Two limits, neither with a cost for a call that ends:

  Watch           the call's text, where the backend streams it (message["tool_call_delta"]: llama-server, the
                  OpenAI-compatible and Anthropic endpoints). The same block over and over for SPAN characters stops
                  the step like a looping answer: asked again with other sampling (robustness._resample_degenerate).
                  Much stricter than the answer's guard: a file may well hold the same block four times.
  with_ceiling    Ollama keeps the call back until it is whole, so there only the length can be limited: num_predict
                  of a step is at most the ceiling. Of 6,055 answers the Ollama journal of 2026-12-20/31 shows finished,
                  the longest had 9,579 tokens: 10,240 is above all of them. Its text can be had with the
                  log-probabilities, but they cost 4 ms a token (0.8B model on the CPU, same vocabulary; about
                  15% of the 9B's speed), paid by every step for a rare case: not used here.
                  It is marked as a limit (LIMIT_ONLY): taken as the length of the answer, it enlarged the
                  9B's context from 28,672 to 40,960 tokens, reloaded it and left 12% of it outside the graphics card.

A step cut at the ceiling inside a call is not repeated as it was: the model is told to write it in pieces
(cut_call.py), and the limit is not raised for the retry.
"""

from __future__ import annotations

from typing import Any

from engine.coding.assist.repetition_guard import prose_unit
from engine.llm.backends.ollama_call_options import LIMIT_ONLY

SETTING = "step_output_ceiling"
SPAN = 3000                 # characters of exact repetition that make a loop (about 1,000 tokens)
MAX_UNIT = 600              # the longest repeated block looked for (at least SPAN / MAX_UNIT = 5 copies)
KEY = 32                    # the last characters, whose earlier copy gives the length of the block
CHECK_EVERY = 500
LOCAL = ("ollama", "importable", "steered", "llamacpp", "mlx")     # ModelInfo.source of what runs on this computer
ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}


def repeated_block(text: str) -> int | None:
    """Length of the block that fills the last SPAN characters of text, or None."""
    if len(text) < SPAN + KEY:
        return None
    end = len(text)
    at = text.rfind(text[end - KEY:], end - KEY - MAX_UNIT, end - 1)
    if at < 0:
        return None
    period = end - KEY - at
    if period > MAX_UNIT or text[end - SPAN + period:] != text[end - SPAN:end - period]:
        return None
    if not text[end - SPAN:].strip():
        return period
    return period if prose_unit(text[end - max(period, KEY):]) else None      # a table, zeros, encoded data: data


class Watch:
    """The streamed text of one step's calls; `feed` is True once it only repeats itself. Never raises."""

    def __init__(self) -> None:
        self.reason = ""
        self._index: Any = None
        self._tail = ""
        self._escape = False
        self._unchecked = 0

    def feed(self, message: dict) -> bool:
        for delta in message.get("tool_call_delta") or ():
            if delta.get("index") != self._index:          # another call: its own text
                self._index, self._tail, self._escape, self._unchecked = delta.get("index"), "", False, 0
            piece = delta.get("arguments")
            if isinstance(piece, str) and piece:
                self._add(piece)
        return bool(self.reason)

    def _add(self, piece: str) -> None:
        self._unchecked += len(piece)
        self._tail += self._plain(piece)
        if self._unchecked < CHECK_EVERY or self.reason:
            return
        self._unchecked = 0
        self._tail = self._tail[-(SPAN + MAX_UNIT + KEY):]
        period = repeated_block(self._tail)
        if period is not None:
            self.reason = f"a tool call repeats the same {period}-character block for {SPAN} characters"

    def _plain(self, piece: str) -> str:
        """The JSON string's text (\\n is a new line), a pair cut between two pieces included."""
        if "\\" not in piece and not self._escape:
            return piece
        out = []
        for char in piece:
            if self._escape:
                out.append(ESCAPES.get(char, char))
                self._escape = False
            elif char == "\\":
                self._escape = True
            else:
                out.append(char)
        return "".join(out)


def ceiling(loop: Any) -> int:
    """The most tokens a step of the turn's model may write (0 = no limit): the local models only."""
    model = getattr(getattr(loop, "_config", None), "model", None)
    if getattr(model, "source", "ollama") not in LOCAL or str(getattr(model, "name", "")).endswith("cloud"):
        return 0
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    try:
        return max(0, int(getattr(agent, SETTING, 0) or 0))
    except (TypeError, ValueError):
        return 0


def with_ceiling(loop: Any, options: dict, think: Any) -> dict:
    """The options of a step that may call a tool, its num_predict within the ceiling (twice it when the model thinks:
    the reasoning is written too, and it is visible)."""
    most = ceiling(loop) * (2 if think else 1)
    current = options.get("num_predict")
    if not most or not getattr(loop, "_tools", None) or (isinstance(current, int) and 0 < current <= most):
        return options
    return {**options, "num_predict": most, LIMIT_ONLY: True}


def reached(loop: Any, turn: Any) -> bool:
    """The step was stopped by the ceiling."""
    most = ceiling(loop)
    return bool(most) and getattr(turn, "done_reason", "") == "length" and int(getattr(turn, "eval_count", 0) or 0) >= most


__all__ = ["SPAN", "Watch", "ceiling", "reached", "repeated_block", "with_ceiling"]
