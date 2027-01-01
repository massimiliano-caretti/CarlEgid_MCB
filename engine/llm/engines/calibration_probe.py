"""
What one request of the engine calibration proves, and the statistics a measure is made of (RT-4, "a calibration that
cannot lie"; calibration_driver.py asks, calibration_store.py keeps).

Each request ends with one outcome (classify_answer, classify_error):
  ok                   visible text and at least MIN_TOKENS tokens: its speeds count
  empty_answer         the answer ended with nothing at all (or only blanks)
  eos_or_special_only  the model wrote only an end-of-sequence or a special token (<|im_end|>, </s>, <eos> ...): the
                       false failures seen with Inkling, whose one-token warm-up ended on its EOS. Not a broken engine:
                       the warm-up asks again with another prompt (calibration_driver.WARM_UPS)
  too_few_tokens       visible text, but too few tokens to time the writing
  runtime_error        the engine failed (an error, another engine than the one measured answered)
  timeout              no answer within the request's time
  oom                  out of memory (the GPU's or the host's)
Only "ok" requests enter the statistics; a runtime_error, timeout or oom stops the attempt at once (FATAL).

The statistics: per metric its median, its 95th percentile (linear interpolation, the p95 of one value is that value)
and how many values made them, the cold ones (the first request after a load: load_s, ttft_s, decode_tps) apart from
the warm ones (the requests after it: ttft_s, decode_tps, prompt_tps). A single slow outlier among the warm requests
moves the p95, never the median the selector reads.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Iterable

OK, EMPTY, EOS, FEW = "ok", "empty_answer", "eos_or_special_only", "too_few_tokens"
ERROR, TIMEOUT, OOM = "runtime_error", "timeout", "oom"
OUTCOMES = (OK, EMPTY, EOS, FEW, ERROR, TIMEOUT, OOM)
FATAL = (OOM, TIMEOUT, ERROR)                      # the engine cannot answer: the attempt stops (most telling first)
SILENT = (EMPTY, EOS)                              # the warm-up asks again with another prompt
MIN_TOKENS = 8                                     # a writing speed needs this many tokens (the first one apart)
METHOD = 3                                         # the measure's method: 0 = one sample per prompt (before RT-4),
#                                                    2 = every round asked the same questions (a draft that copies the
#                                                    answer before looked like speed), 3 = other questions each round

# The text special tokens leave in an answer when an engine streams them (chat templates of the common families).
SPECIAL = re.compile(r"<\|[^<>|\s]{1,40}\|>|</?s>|<(?:eos|bos|pad|unk|eot|end_of_turn|start_of_turn|endoftext)>|"
                     r"\[/?INST\]|</?think>|<\|?im_(?:start|end)\|?>", re.IGNORECASE)
_OOM = re.compile(r"out of memory|\boom\b|cudamalloc|failed to allocate|cannot allocate|insufficient memory|"
                  r"not enough memory|memory allocation", re.IGNORECASE)


def visible(text: str) -> str:
    """The text of an answer without its special tokens and blanks."""
    return SPECIAL.sub("", text or "").strip()


@dataclass
class Probe:
    """One request: its outcome and timings (seconds from the request's start)."""
    outcome: str
    prompt: str = ""
    first_s: float = 0.0                           # the first streamed piece of any kind: the engine answered
    ttft_s: float = 0.0                            # the first token of text (0 = none)
    decode_s: float = 0.0                          # from the first token to the last
    eval_tokens: int = 0
    prompt_tokens: int = 0
    error: str = ""

    @property
    def decode_tps(self) -> float:
        return (self.eval_tokens - 1) / self.decode_s if self.eval_tokens > 1 and self.decode_s > 0 else 0.0

    @property
    def prompt_tps(self) -> float:
        return self.prompt_tokens / self.ttft_s if self.prompt_tokens and self.ttft_s > 0 else 0.0

    def to_dict(self) -> dict[str, Any]:
        found = {key: (round(value, 4) if isinstance(value, float) else value) for key, value in asdict(self).items()
                 if value or key == "outcome"}
        return found


def classify_answer(text: str, chunks: int, eval_count: int, min_tokens: int = MIN_TOKENS) -> str:
    """The outcome of an answer that ended normally (`text` its content and thinking, `chunks` its pieces with any,
    `eval_count` the tokens the engine counted, 0 when it says none)."""
    if visible(text):
        return OK if max(eval_count, chunks) >= min_tokens else FEW
    if SPECIAL.search(text or "") or (not text and eval_count > 0):
        return EOS                                 # a special token, or a token counted that wrote nothing at all
    return EMPTY                                   # nothing, or only blanks


def classify_error(exc: BaseException) -> str:
    """timeout, oom or runtime_error from an exception (its class and message, any engine's wording)."""
    name = type(exc).__name__
    if isinstance(exc, TimeoutError) or "timeout" in name.lower():
        return TIMEOUT
    return OOM if _OOM.search(f"{name} {exc}") else ERROR


def worst(outcomes: Iterable[str]) -> str:
    """The reason of a failed attempt: the most telling fatal outcome, else the most frequent one that is not ok."""
    found = Counter(outcome for outcome in outcomes if outcome != OK)
    for outcome in FATAL:
        if found.get(outcome):
            return outcome
    return found.most_common(1)[0][0] if found else ""


# ---------------------------------------------------------------------------------------------- statistics
def percentile(values: list[float], share: float) -> float:
    """The `share` (0..1) percentile by linear interpolation between the closest ranks."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * share
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def spread(values: Iterable[float]) -> dict[str, float] | None:
    """{"median", "p95", "n"} of the positive values; None when there is none."""
    found = [float(value) for value in values if value and value > 0]
    if not found:
        return None
    return {"median": round(statistics.median(found), 4), "p95": round(percentile(found, 0.95), 4), "n": len(found)}


def _stats(rows: dict[str, Iterable[float]]) -> dict[str, dict[str, float]]:
    return {name: found for name, values in rows.items() if (found := spread(values)) is not None}


def cold_stats(loads: list[float], probes: list[Probe]) -> dict[str, dict[str, float]]:
    """The cold side: the load (start to the first answer), and the first request's own first token and writing."""
    good = [probe for probe in probes if probe.outcome == OK]
    return _stats({"load_s": loads, "ttft_s": [p.ttft_s for p in good], "decode_tps": [p.decode_tps for p in good]})


def warm_stats(probes: list[Probe]) -> dict[str, dict[str, float]]:
    """The warm side: first token and writing over every ok request, the prompt reading over the longest prompt's."""
    good = [probe for probe in probes if probe.outcome == OK]
    longest = max(good, key=lambda probe: probe.prompt_tokens).prompt if good else ""
    return _stats({"ttft_s": [p.ttft_s for p in good], "decode_tps": [p.decode_tps for p in good],
                   "prompt_tps": [p.prompt_tps for p in good if p.prompt == longest]})


def median_of(stats: dict[str, dict[str, float]], name: str) -> float:
    return float((stats.get(name) or {}).get("median") or 0.0)


__all__ = ["EMPTY", "EOS", "ERROR", "FATAL", "FEW", "METHOD", "MIN_TOKENS", "OK", "OOM", "OUTCOMES", "Probe",
           "SILENT", "SPECIAL", "TIMEOUT", "classify_answer", "classify_error", "cold_stats", "median_of",
           "percentile", "spread", "visible", "warm_stats", "worst"]
