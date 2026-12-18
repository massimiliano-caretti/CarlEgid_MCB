"""
An engine's recent behaviour for the total-time selector (RT-6), from the live metrics' records (engine/llm/speeds/
inference_metrics.py, memory only, the newest RECORDS calls) and the selector's own memory of its switches.

  failures     a call that ended in an error (out of memory and timeouts weigh more), or a request the turn routed to
               the engine that another engine answered (RT-3's attribution: a fallback), each weighed by how recent
               it is (half of it every HALF_LIFE_S): a temporary penalty that fades by itself
  slow         an answer written at less than ANOMALY_SHARE of the calibrated decode speed (enough tokens to tell):
               it counts as half a failure, and the observed speed replaces the calibrated one while it lasts
  p_fail       failures / (failures + successes + 1): the probability that the engine fails now, which total_time.py
               turns into the restarts' expected seconds
  penalty      from REPEATED weighted failures on: PENALTY_S per failure (decaying with them)

Memory (process-wide, gone at a restart): when the selector last switched to each engine (the minimum residency) and
which engine served each chat's last turn of a model (the prompt cache it holds, the next-turn prediction).
"""

from __future__ import annotations

import re
import statistics
import time
from typing import Any, Iterable

from engine.llm.engines.total_time import Health

HALF_LIFE_S = 900.0
ANOMALY_SHARE = 0.5
MIN_SPEED_TOKENS = 32                  # an answer this long tells a speed
REPEATED = 2.0
PENALTY_S = 5.0
WEIGHTS = {"oom": 2.0, "timeout": 1.5, "error": 1.0, "fallback": 1.0, "slow": 0.5}
USED = {"llama-server": "llamacpp"}    # the call meter's engine names -> the selector's (the rest are the same)
MAX_CHATS = 256
_OOM = re.compile(r"out of memory|\boom\b|cudamalloc|failed to allocate|cannot allocate", re.IGNORECASE)
_TIMEOUT = re.compile(r"timeout|timed out", re.IGNORECASE)


def _kind(record: dict[str, Any]) -> str:
    text = str(record.get("error") or "")
    return "oom" if _OOM.search(text) else "timeout" if _TIMEOUT.search(text) else "error"


def health(engine: str, names: Iterable[str], records: Iterable[dict[str, Any]], *, now: float | None = None,
           calibrated_tps: float = 0.0) -> Health:
    """The recent behaviour of `engine` serving the model `names` (its logical and runtime names)."""
    return healths({engine: calibrated_tps}, names, records, now=now)[engine]


def healths(engines: dict[str, float], names: Iterable[str], records: Iterable[dict[str, Any]], *,
            now: float | None = None) -> dict[str, Health]:
    """health() of several engines ({engine: its calibrated decode speed}) in one pass over the records."""
    now = time.time() if now is None else now
    wanted = {name for name in names if name}
    tally = {engine: [0.0, 0.0, {}, []] for engine in engines}     # failed, ok, counts, slow speeds
    for record in records:
        if record.get("model") not in wanted and record.get("requested_model") not in wanted:
            continue
        label = record.get("engine") or ""
        used = USED.get(label, label)
        asked = record.get("requested_engine") if record.get("fallback") else None
        kind, engine = "", used
        if asked in tally and asked != used:
            kind, engine = "fallback", asked
        elif used not in tally:
            continue
        elif record.get("status") == "error":
            kind = _kind(record)
        else:
            rate, tokens, calibrated = record.get("tokens_per_s"), record.get("generated_tokens") or 0, engines[used]
            if rate and tokens >= MIN_SPEED_TOKENS and calibrated > 0 and rate < calibrated * ANOMALY_SHARE:
                kind = "slow"
                tally[used][3].append(float(rate))
        weight = 0.5 ** (max(0.0, now - float(record.get("started") or 0.0)) / HALF_LIFE_S)
        row = tally[engine]
        if not kind:
            row[1] += weight
            continue
        row[0] += WEIGHTS[kind] * weight
        row[2][kind] = row[2].get(kind, 0) + 1
    found: dict[str, Health] = {}
    for engine, (failed, ok, counts, speeds) in tally.items():
        result = found[engine] = Health(failures=round(failed, 3), p_fail=failed / (failed + ok + 1.0))
        if failed >= REPEATED:
            result.penalty_s = PENALTY_S * failed
        if speeds:
            result.decode_tps = statistics.median(speeds)
        if counts:
            result.note = "recent " + ", ".join(f"{kind} x{count}" for kind, count in sorted(counts.items()))
    return found


def typical_e2e(engine: str, records: Iterable[dict[str, Any]]) -> float:
    """The median length (s) of the engine's recent calls that ended well (0 = none seen)."""
    found = [float(record["e2e_ms"]) / 1000 for record in records
             if USED.get(str(record.get("engine") or ""), record.get("engine")) == engine
             and record.get("status") == "ok" and record.get("e2e_ms")]
    return statistics.median(found) if found else 0.0


class Memory:
    """The selector's switches and each chat's last engine (module docstring)."""

    def __init__(self) -> None:
        self.switched_at: dict[str, float] = {}
        self.last: dict[tuple[str, str], tuple[str, float]] = {}

    def age(self, engine: str, now: float | None = None) -> float | None:
        """Seconds since the selector switched to `engine` (None = it did not)."""
        at = self.switched_at.get(engine)
        return None if at is None else (time.time() if now is None else now) - at

    def served(self, conversation: str, model: str) -> str:
        found = self.last.get((conversation, model))
        return found[0] if found else ""

    def note(self, conversation: str, model: str, engine: str, *, switched: bool, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if switched:
            self.switched_at[engine] = now
        if conversation:
            self.last.pop((conversation, model), None)
            self.last[(conversation, model)] = (engine, now)
            while len(self.last) > MAX_CHATS:
                self.last.pop(next(iter(self.last)))


MEMORY = Memory()


__all__ = ["ANOMALY_SHARE", "HALF_LIFE_S", "MEMORY", "Memory", "PENALTY_S", "REPEATED", "health", "healths", "typical_e2e"]
