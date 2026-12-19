"""
RT-9 (engines.llamacpp_router): llama.cpp's router mode compared with CarlEgid's own manager, by the same requests
through the very same path a chat takes (the backend's chat_stream), only the manager differing. Run ONLY by RT-10's
GPU campaign with the GPU free (it starts models); nothing here runs by itself.

For each manager (CarlEgid's own: backend.router None; the router: a RouterHost attached for the run), from a cold
GPU (the backend's server and the router stopped, CarlEgid's own Ollama models unloaded by the caller):
  ready_s     the first request of model A: its start (or load in the router) to its first token
  decode_tps  generation tokens per second over the warm requests of A (llama-server's own timings)
  prompt_tps  prompt tokens per second of the longest warm prompt
  swap_s      the first request of model B after A (a restart for CarlEgid's own; a load, A kept when it fits, for
              the router)
  back_s      A again after B (the router may still hold A: no load at all)
Each request's outcome is kept; a manager whose requests fail is "failed" with its error, never a measure. The
verdict (verdict()): the router is better only when every number of both is measured, its swap and way back are
both at least SWAP_GAIN shorter and its decode speed is no more than DECODE_LOSS slower; else CarlEgid's own stays.
"""

from __future__ import annotations

import asyncio
import time
from statistics import median
from typing import Any, Callable

OPTIONS = {"temperature": 0, "seed": 7, "num_predict": 96}
WARM = ("Answer in two sentences: what is a prime number?",
        "Write a Python function that returns the n-th Fibonacci number iteratively. Code only, no comments.",
        "Explain in plain words, in about one hundred words, why the sea is salty.")
FIRST = "Write three short sentences about the sea."
SWAP_GAIN, DECODE_LOSS = 0.10, 0.03
STOP_NAME = "\x00router-compare"
REQUEST_TIMEOUT_S = 300.0


async def _ask(backend: Any, model: str, text: str, clock: Callable[[], float]) -> dict[str, Any]:
    """One streamed answer: its first token, tokens and llama-server's timings (an error is its outcome)."""
    began, first, final = clock(), None, {}

    async def read() -> None:
        nonlocal first, final
        async for chunk in backend.chat_stream(model, [{"role": "user", "content": text}], think=False,
                                               options=dict(OPTIONS)):
            if first is None and (chunk.get("message") or {}).get("content"):
                first = clock()
            if chunk.get("done"):
                final = chunk
    try:
        await asyncio.wait_for(read(), timeout=REQUEST_TIMEOUT_S)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    if first is None:
        return {"ok": False, "error": "no text answered"}
    tokens, nanos = int(final.get("eval_count") or 0), int(final.get("eval_duration") or 0)
    prompt, prompt_nanos = int(final.get("prompt_new_tokens") or final.get("prompt_eval_count") or 0), \
        int(final.get("prompt_eval_duration") or 0)
    return {"ok": True, "first_s": round(first - began, 3),
            "decode_tps": round(tokens * 1e9 / nanos, 3) if tokens > 1 and nanos > 0 else None,
            "prompt_tps": round(prompt * 1e9 / prompt_nanos, 3) if prompt > 0 and prompt_nanos > 0 else None}


async def measure(backend: Any, router: Any, models: tuple[str, str],
                  clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """One manager's numbers (module docstring): `router` None = CarlEgid's own. The backend's router is put back."""
    first, second = models
    before = getattr(backend, "router", None)
    backend.router = router
    try:
        await _cold(backend, router)
        asked: list[dict[str, Any]] = [await _ask(backend, first, FIRST, clock)]
        warm = [await _ask(backend, first, text, clock) for text in WARM]
        asked += warm
        swap = await _ask(backend, second, FIRST, clock)
        back = await _ask(backend, first, FIRST, clock)
        asked += [swap, back]
        failed = next((item for item in asked if not item["ok"]), None)
        if failed is not None:
            return {"manager": _name(router), "ok": False, "error": failed["error"]}
        decode = [item["decode_tps"] for item in warm if item.get("decode_tps")]
        prompt = [item["prompt_tps"] for item in warm if item.get("prompt_tps")]
        return {"manager": _name(router), "ok": True, "ready_s": asked[0]["first_s"],
                "decode_tps": round(median(decode), 3) if decode else None,
                "prompt_tps": round(max(prompt), 3) if prompt else None,
                "swap_s": swap["first_s"], "back_s": back["first_s"],
                "router_loads": list(getattr(router, "loads", []) or [])}
    finally:
        await _cold(backend, router)
        backend.router = before


async def _cold(backend: Any, router: Any) -> None:
    """The backend's server and the router stopped (a cleanup: never raises)."""
    try:
        await backend.yield_to_chat(STOP_NAME, 0.0)
    except Exception:
        pass
    if router is not None:
        try:
            await router.stop()
        except Exception:
            pass


def _name(router: Any) -> str:
    return "own" if router is None else "router"


def verdict(own: dict[str, Any], routed: dict[str, Any]) -> tuple[str, str]:
    """("router" | "own", why): the router only when measurably better on swaps and not slower at decoding."""
    if not own.get("ok") or not routed.get("ok"):
        return "own", f"not measured both ways ({own.get('error') or routed.get('error')})"
    names = ("ready_s", "swap_s", "back_s", "decode_tps")
    if any(not isinstance(item.get(name), (int, float)) for item in (own, routed) for name in names):
        return "own", "a number not measured"
    if min(own["swap_s"], own["back_s"]) <= 0 or own["decode_tps"] <= 0:
        return "own", "a number not measured"
    swap = 1 - routed["swap_s"] / own["swap_s"]
    back = 1 - routed["back_s"] / own["back_s"]
    decode = routed["decode_tps"] / own["decode_tps"] - 1
    why = f"swap {swap:+.0%} shorter, way back {back:+.0%} shorter, decode {decode:+.1%}"
    if swap >= SWAP_GAIN and back >= SWAP_GAIN and decode >= -DECODE_LOSS:
        return "router", why
    return "own", why


async def compare(backend: Any, router: Any, models: tuple[str, str],
                  clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Both managers measured one after the other on the same two models, and the verdict."""
    own = await measure(backend, None, models, clock)
    routed = await measure(backend, router, models, clock)
    chosen, why = verdict(own, routed)
    return {"models": list(models), "own": own, "router": routed, "verdict": chosen, "why": why}


__all__ = ["compare", "measure", "verdict"]
