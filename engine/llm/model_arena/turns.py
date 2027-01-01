"""
One model's answer in a Model Arena run: streamed, throttled and measured.

  deltas        the text (and the reasoning, when asked) gathered and sent at most every THROTTLE_S, never one event
                per token; the last piece at the end
  TTFT          wall time from the request to the first token, the model's load included (`load_ms` says how much
                of it was the load; `warm` whether the model was already loaded)
  tok/s         Ollama's own eval_count / eval_duration (the generation alone); when an answer is stopped before
                Ollama's final record, the pieces received over the time since the first one
  tokens        prompt_eval_count and eval_count
  VRAM          the planner's estimate before the load (planned_mb), the model's VRAM on /api/ps after the answer
                (model_vram_mb, size_mb) and the GPU's highest use while it answered (nvidia-smi, sampled every
                SAMPLE_S only while a model answers; nothing on a machine without it)

The answer stops at once when the owner stops the run or a chat turn starts (checked at each flush).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any, Awaitable, Callable

THROTTLE_S = 0.08                 # at most ~12 updates a second per answer
SAMPLE_S = 1.0
NS = 1e9


class VramSampler:
    """The GPU's highest use while a model answers (nvidia-smi through the given probe)."""

    def __init__(self, probe: Callable[[], Awaitable[Any]] | None, interval_s: float = SAMPLE_S):
        self.probe, self.interval_s = probe, interval_s
        self.peak_mb = 0
        self.total_mb = 0
        self.available = False
        self._task: asyncio.Task | None = None

    async def sample(self) -> None:
        if self.probe is None:
            return
        try:
            memory = await self.probe()
        except Exception:                          # a failed probe: no number, never a failed answer
            return
        if getattr(memory, "available", False):
            self.available = True
            self.total_mb = int(memory.total_mb)
            self.peak_mb = max(self.peak_mb, int(memory.used_mb))

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval_s)
            await self.sample()

    async def __aenter__(self) -> "VramSampler":
        await self.sample()
        if self.available:                         # no GPU information: a single probe, no loop
            self._task = asyncio.create_task(self._loop())
        return self

    async def __aexit__(self, *_exc) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self.sample()

    def numbers(self) -> dict:
        return {"gpu_peak_mb": self.peak_mb, "gpu_total_mb": self.total_mb} if self.available else {}


def _ms(nanoseconds: Any) -> int | None:
    return round(nanoseconds / 1e6) if isinstance(nanoseconds, (int, float)) and nanoseconds > 0 else None


def measurements(final: dict, started: float, first: float | None, ended: float, pieces: int) -> dict:
    """The numbers of one answer from Ollama's final record and the wall clock."""
    output = int(final.get("eval_count") or 0) or pieces
    eval_s = (final.get("eval_duration") or 0) / NS
    if eval_s > 0 and final.get("eval_count"):
        rate = final["eval_count"] / eval_s
    else:
        span = ended - first if first is not None else 0
        rate = pieces / span if span > 0 and pieces else None
    return {"ttft_ms": round((first - started) * 1000) if first is not None else None,
            "total_ms": round((ended - started) * 1000),
            "load_ms": _ms(final.get("load_duration")),
            "prompt_ms": _ms(final.get("prompt_eval_duration")),
            "prompt_tokens": int(final.get("prompt_eval_count") or 0) or None,
            "output_tokens": output,
            "tokens_per_s": round(rate, 2) if rate else None,
            "done_reason": final.get("done_reason") or ""}


async def answer(ollama: Any, name: str, messages: list[dict], options: dict, think: bool | None,
                 emit: Callable[[dict], None], slot: str, should_stop: Callable[[], str],
                 gpu_probe: Callable[[], Awaitable[Any]] | None = None, *, throttle_s: float = THROTTLE_S,
                 clock: Callable[[], float] = time.monotonic, sample_s: float = SAMPLE_S) -> dict:
    """Streams one answer to `emit` ({"type": "delta", slot, text, thinking}) and returns its measurements."""
    text, thinking, final = [], [], {}
    pieces, first, stopped = 0, None, ""
    started = clock()
    last = started

    def flush() -> None:
        nonlocal last
        if text or thinking:
            emit({"type": "delta", "slot": slot, "text": "".join(text), "thinking": "".join(thinking)})
            text.clear()
            thinking.clear()
        last = clock()

    async with VramSampler(gpu_probe, sample_s) as sampler:
        stream = ollama.chat_stream(name, messages, think=think, options=options)
        async with contextlib.aclosing(stream):       # a stopped answer closes Ollama's stream: it stops generating
            async for chunk in stream:
                message = chunk.get("message") or {}
                piece, reasoning = message.get("content") or "", message.get("thinking") or ""
                if piece or reasoning:
                    pieces += 1
                    first = first if first is not None else clock()
                    text.append(piece)
                    thinking.append(reasoning)
                if chunk.get("done"):
                    final = chunk
                    break
                if clock() - last >= throttle_s:
                    flush()
                    stopped = should_stop()
                    if stopped:
                        break
        flush()
    result = measurements(final, started, first, clock(), pieces)
    if stopped:
        result["stopped"] = stopped
    return {**result, **sampler.numbers()}
