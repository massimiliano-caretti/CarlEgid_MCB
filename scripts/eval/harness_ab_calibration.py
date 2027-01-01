"""
The calibration of the harness A/B (about 10-15 minutes, inside the 3-hour budget): for each set of weights the arms
need (arm A's model today, the 27B GGUF of CarlEgid's llama-server), three requests through the engine's /v1:

    cold    max_tokens 1 on a prompt no cache holds, right after the OTHER weights ran: load + prefill
    warm    max_tokens 1 on another uncached prompt of the same length: prefill only -> prefill tok/s = tokens / s
    decode  the warm prompt again (now cached) with max_tokens DECODE_TOKENS -> generation tok/s
    load_s = cold - warm (a model switch costs this; the planner's S)

The order today -> big -> today makes both loads real switches. llama-server's own "timings" are used when the
answer carries them (exact prefill / generation speeds); otherwise the wall clock of each request. Every request
has a timeout and the whole calibration a ceiling (CALIBRATION_MAX_S): a model that cannot answer in time is
reported, never waited for.
"""

from __future__ import annotations

import time
import uuid
from typing import Callable

from harness_ab_planner import Speeds

PROMPT_WORDS = 1200                      # about 1500-1800 tokens: a realistic first chunk, quick at a few tok/s
DECODE_TOKENS = 96
REQUEST_TIMEOUT_S = 420.0
CALIBRATION_MAX_S = 15 * 60.0
WORDS = ("module", "function", "returns", "value", "error", "list", "test", "file", "line", "case", "input",
         "output", "number", "string", "check", "change", "class", "method", "call", "result")


def probe_prompt(words: int = PROMPT_WORDS) -> str:
    """A deterministic text with a unique first line: no prompt cache can hold it."""
    body = " ".join(WORDS[(i * 7 + i // 13) % len(WORDS)] for i in range(words))
    return f"[{uuid.uuid4().hex}] Read the notes below, then answer with one short sentence.\n{body}"


def _timed(post: Callable[[dict], dict], model: str, prompt: str, max_tokens: int) -> tuple[float, dict]:
    started = time.monotonic()
    answer = post({"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens,
                   "temperature": 0, "stream": False})
    return time.monotonic() - started, answer if isinstance(answer, dict) else {}


def measure(post: Callable[[dict], dict], model: str) -> dict:
    """The three requests on one model: {cold_s, warm_s, decode_s, prompt_tokens, completion_tokens, speeds}."""
    cold_s, _ = _timed(post, model, probe_prompt(), 1)
    prompt = probe_prompt()
    warm_s, warm = _timed(post, model, prompt, 1)
    decode_s, decoded = _timed(post, model, prompt, DECODE_TOKENS)
    prompt_tokens = int((warm.get("usage") or {}).get("prompt_tokens") or PROMPT_WORDS * 1.3)
    generated = int((decoded.get("usage") or {}).get("completion_tokens") or DECODE_TOKENS)
    timings = decoded.get("timings") if isinstance(decoded.get("timings"), dict) else {}
    prefill = float((warm.get("timings") or {}).get("prompt_per_second") or 0) or prompt_tokens / max(warm_s, 0.05)
    decode = float(timings.get("predicted_per_second") or 0) or generated / max(decode_s, 0.05)
    return {"model": model, "cold_s": round(cold_s, 1), "warm_s": round(warm_s, 1), "decode_s": round(decode_s, 1),
            "prompt_tokens": prompt_tokens, "completion_tokens": generated,
            "speeds": Speeds(round(max(0.0, cold_s - warm_s), 1), round(prefill, 1), round(decode, 2))}


def calibrate(post: Callable[[dict], dict], probes: dict[str, str], clock, say: Callable[[str], None] = print) -> dict:
    """
    probes: residency -> the /v1 model name to time. Returns {"speeds": {residency: Speeds}, "measures": [...],
    "switch_s": the slowest load, "seconds": the calibration's own time}. A probe that fails raises RuntimeError.
    """
    started = clock.now()
    order = list(probes)
    if len(order) > 1:
        order.append(order[0])                              # back to the first: its load is a real switch too
    measures, speeds = [], {}
    for residency in order:
        if clock.now() - started > CALIBRATION_MAX_S:
            raise RuntimeError(f"calibration over {CALIBRATION_MAX_S / 60:.0f} min: the models are too slow to plan")
        say(f"  calibration: {probes[residency]} ...")
        try:
            found = measure(post, probes[residency])
        except Exception as exc:                            # the model is missing or does not answer in time
            raise RuntimeError(f"calibration of {probes[residency]} failed: {type(exc).__name__}: {exc}") from exc
        measures.append({"residency": residency, **{k: v for k, v in found.items() if k != "speeds"},
                         "load_s": found["speeds"].load_s, "prefill_tps": found["speeds"].prefill_tps,
                         "decode_tps": found["speeds"].decode_tps})
        earlier = speeds.get(residency)
        current = found["speeds"]
        speeds[residency] = current if earlier is None else Speeds(max(earlier.load_s, current.load_s),
                                                                   earlier.prefill_tps, earlier.decode_tps)
        say(f"    load {current.load_s:.0f} s, prefill {current.prefill_tps:.0f} tok/s, "
            f"generation {current.decode_tps:.1f} tok/s")
    return {"speeds": speeds, "measures": measures, "switch_s": max(s.load_s for s in speeds.values()),
            "seconds": round(clock.now() - started, 1)}


def fake_calibration(probes: dict[str, str], speeds: dict[str, Speeds], clock, seconds: float = 600.0) -> dict:
    """The dry run's calibration: the given speeds, the virtual clock advanced by its usual length."""
    clock.sleep(seconds)
    probed = {r: speeds[r] for r in probes if r in speeds} or dict(speeds)      # only the weights the arms load
    return {"speeds": dict(speeds), "measures": [{"residency": r, "model": m, "fake": True} for r, m in probes.items()],
            "switch_s": max(s.load_s for s in probed.values()), "seconds": seconds}
