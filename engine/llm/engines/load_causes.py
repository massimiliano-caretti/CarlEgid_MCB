"""
Why one model load took 3 s and another 252 s (RT-5): the causes a load profile (load_profile.py) can show, each with
the numbers that show it, and the per-model summary GET /api/engines gives. Pure functions over the profile dicts.

A cause is named only when the measures show it (thresholds below); a load the measures do not explain has no cause,
never a guess:

  cold_cache            the weights were mostly NOT in the page cache before the load (sampled residency below
                        COLD_SHARE) and the load read a good part of them from the disk (>= READ_SHARE of their size)
  slow_disk             the load read at least SLOW_DISK_MIN_MB from the disk at under SLOW_DISK_MB_S on average
  memory_pressure       the load's machine stalled on memory (PSI "some" for >= STALL_SHARE of the load and at least
                        STALL_MIN_S), or the weights had been cached and evicted (>= EVICTED_SHARE of the sampled
                        pages, cachestat), or the free memory before the load could not hold the weights
  gpu_transfer_or_init  a slow load (>= SLOW_LOAD_S) of weights already cached that read almost nothing from the disk,
                        none of the causes above shown: the time went to the GPU upload or the engine's own
                        initialisation (the log's phases say which)
  lazy_weight_reads     the FIRST request read >= LAZY_READ_SHARE of the weights' size (and >= LAZY_READ_MIN_MB) from
                        the disk: weights mapped but not read at load (llama.cpp's mmap of the experts left on the
                        CPU) were faulted in while the prompt was processed
  long_first_prompt     the first request's prompt processing took >= LONG_PROMPT_S (its tokens and speed given)

Advice names an EXISTING switch only when a cause of the model's own loads points to it, never changing it:
cold_cache -> engines.page_cache_warm (the weights fit the budget), lazy_weight_reads (or llama.cpp's own log line
"tensor overrides to CPU are used with mmap enabled" with a long first prompt) -> llamacpp.mmap: off (llama.cpp's
--load-mode none: the weights read once at the load, sequentially), memory_pressure -> llamacpp.mlock stays off (pinned
weights take the memory the rest needs) and no warming while it lasts.
"""

from __future__ import annotations

from statistics import median
from typing import Any, Iterable

MB = 1 << 20
COLD_SHARE = 0.5
READ_SHARE = 0.25
SLOW_DISK_MB_S, SLOW_DISK_MIN_MB = 400.0, 1024.0
STALL_SHARE, STALL_MIN_S = 0.05, 1.0
EVICTED_SHARE = 0.25
SLOW_LOAD_S = 10.0
LITTLE_READ_SHARE = 0.10
LAZY_READ_SHARE, LAZY_READ_MIN_MB = 0.10, 256.0
LONG_PROMPT_S = 30.0
CAUSES = ("cold_cache", "slow_disk", "memory_pressure", "gpu_transfer_or_init", "lazy_weight_reads",
          "long_first_prompt")


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def causes(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """The causes the profile's measures show, each {"cause", "evidence"} (see the module docstring)."""
    found: list[dict[str, Any]] = []
    weights_mb = (_number(profile.get("weights_mb")) or 0.0)
    load_s = _number(profile.get("load_s")) or 0.0
    before = _number(profile.get("cached_before"))
    read_mb = _number(profile.get("read_mb"))
    if before is not None and before < COLD_SHARE and read_mb is not None and weights_mb \
            and read_mb >= READ_SHARE * weights_mb:
        found.append({"cause": "cold_cache", "evidence": {"cached_before": before, "read_mb": read_mb,
                                                          "weights_mb": weights_mb}})
    rate = _number(profile.get("read_mb_s"))
    if read_mb is not None and read_mb >= SLOW_DISK_MIN_MB and rate is not None and rate < SLOW_DISK_MB_S:
        found.append({"cause": "slow_disk", "evidence": {"read_mb": read_mb, "read_mb_s": rate,
                                                         "peak_mb_s": profile.get("peak_mb_s")}})
    pressure = _pressure(profile, load_s, weights_mb)
    if pressure:
        found.append({"cause": "memory_pressure", "evidence": pressure})
    if not found and load_s >= SLOW_LOAD_S and before is not None and before >= 1 - LITTLE_READ_SHARE and read_mb is not None \
            and weights_mb and read_mb < LITTLE_READ_SHARE * weights_mb:
        found.append({"cause": "gpu_transfer_or_init", "evidence": {"load_s": load_s, "cached_before": before,
                                                                    "read_mb": read_mb,
                                                                    "phases": profile.get("phases") or {}}})
    first = profile.get("first") or {}
    first_read = _number(first.get("read_mb"))
    if first_read is not None and weights_mb and first_read >= max(LAZY_READ_MIN_MB, LAZY_READ_SHARE * weights_mb):
        found.append({"cause": "lazy_weight_reads", "evidence": {"read_mb": first_read, "majflt": first.get("majflt"),
                                                                 "prompt_ms": first.get("prompt_ms")}})
    prompt_ms = _number(first.get("prompt_ms"))
    if prompt_ms is not None and prompt_ms >= LONG_PROMPT_S * 1000:
        found.append({"cause": "long_first_prompt", "evidence": {"prompt_ms": prompt_ms,
                                                                 "prompt_tokens": first.get("prompt_tokens"),
                                                                 "fresh_tokens": first.get("fresh_tokens"),
                                                                 "prompt_tps": first.get("prompt_tps")}})
    return found


def _pressure(profile: dict[str, Any], load_s: float, weights_mb: float) -> dict[str, Any]:
    evidence: dict[str, Any] = {}
    stall = _number(profile.get("stall_some_s"))
    if stall is not None and stall >= max(STALL_MIN_S, STALL_SHARE * load_s):
        evidence["stall_some_s"] = stall
    evicted = _number(profile.get("evicted_before"))
    if evicted is not None and evicted >= EVICTED_SHARE:
        evidence["evicted_before"] = evicted
    available = _number(profile.get("mem_available_mb"))
    before = _number(profile.get("cached_before"))
    if available is not None and weights_mb and available < weights_mb * (1 - (before or 0.0)):
        evidence["mem_available_mb"] = available
    if evidence:
        evidence["stall_full_s"] = profile.get("stall_full_s")
    return evidence


def advice(profiles: Iterable[dict[str, Any]], budget_mb: float | None = None) -> list[dict[str, Any]]:
    """What the model's loads point to: {"setting", "value", "why"} for an existing switch (never applied here)."""
    rows = list(profiles)
    seen = {cause["cause"] for profile in rows for cause in profile.get("causes") or []}
    weights_mb = max((_number(profile.get("weights_mb")) or 0.0 for profile in rows), default=0.0)
    out: list[dict[str, Any]] = []
    if "cold_cache" in seen and "memory_pressure" not in seen and (budget_mb is None or weights_mb <= budget_mb):
        out.append({"setting": "engines.page_cache_warm", "value": True,
                    "why": "loads read the weights from the disk: kept warm in the page cache while idle they load "
                           "from memory"})
    overrides = any((profile.get("log") or {}).get("mmap_cpu_overrides") for profile in rows)
    long_first = "long_first_prompt" in seen
    if any(profile.get("engine") == "llamacpp" for profile in rows) and (
            "lazy_weight_reads" in seen or (overrides and long_first)):
        out.append({"setting": "llamacpp.mmap", "value": "off",
                    "why": "the first prompt read the experts left on the CPU from the disk (mmap): llama.cpp's "
                           "--load-mode none reads them once at the load"})
    if "memory_pressure" in seen:
        out.append({"setting": "llamacpp.mlock", "value": False,
                    "why": "the machine was short of memory: pinned weights would take what the rest needs (no "
                           "warming either while it lasts)"})
    return out


def _quantile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(share * (len(ordered) - 1))))]


def summary(profiles: Iterable[dict[str, Any]], budget_mb: float | None = None) -> list[dict[str, Any]]:
    """Per (engine, model): loads, failures, load seconds (median, p95, min, max), the causes counted, the advice and
    the newest profile; the most loaded first."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for profile in profiles:
        groups.setdefault((str(profile.get("engine") or ""), str(profile.get("model") or "")), []).append(profile)
    rows = []
    for (engine, model), group in groups.items():
        group.sort(key=lambda profile: _number(profile.get("at")) or 0.0)
        times = [t for t in (_number(p.get("load_s")) for p in group if p.get("ok")) if t is not None]
        counted = {cause: 0 for cause in CAUSES}
        for profile in group:
            for cause in profile.get("causes") or []:
                counted[cause["cause"]] = counted.get(cause["cause"], 0) + 1
        rows.append({"engine": engine, "model": model, "loads": len(group),
                     "failed": sum(1 for p in group if not p.get("ok")),
                     "load_s": {"median": round(median(times), 2) if times else None,
                                "p95": _quantile(times, 0.95), "min": min(times, default=None),
                                "max": max(times, default=None)},
                     "causes": {cause: count for cause, count in counted.items() if count},
                     "advice": advice(group, budget_mb), "last": group[-1]})
    return sorted(rows, key=lambda row: (-row["loads"], row["model"]))


__all__ = ["CAUSES", "advice", "causes", "summary"]
