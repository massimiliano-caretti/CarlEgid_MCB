"""
Statistics of the turn traces by WHY each file was written (I219-17): a representative sample or the problems only.

    python scripts/bench/trace_stats.py [--days 7] [--root data/traces] [--split]

The external report of 2026-10-25 measured "prefill 55%, load 19%, generation 24%" on traces written only for turns
with a problem (agent.trace: errors): a biased sample. With agent.trace_sample_every N, one problem-free turn in N is
written too, and every file's first record says "sampled", "problem" or "always" (older files: "unknown").

Per group, on the model calls of kind "step":
  calls, turns           how many
  share_*                load / prefill / generation share of the backend time (Ollama's durations)
  first_token_s, call_s  median and p90 of the time to the first token and of a call
  turn_s                 median and p90 of a turn's model time (its calls summed)
  new_tokens             median and p90 of the prompt tokens read again (prefill_new_tokens, else prompt_eval_count)
Only the "sampled" group (with "always") describes the ordinary traffic; "problem" describes what went wrong.

--split (Q3, live page reading) adds, per group, the wall time of a turn spent in each part (median and p90):
  model_s, search_s, pages_s, other_tools_s   the union of the intervals of the model calls (every kind), of web_search,
                                              of fetch_webpage / view_webpage and of the other tools: calls that run
                                              side by side count once (a record's "time" is its end)
  pages, pages_failed                          page reads of a turn and how many came back failed
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NS = 1e9
PARTS = {"web_search": "search_s", "fetch_webpage": "pages_s", "view_webpage": "pages_s"}
SPLIT_KEYS = ("model_s", "search_s", "pages_s", "other_tools_s", "pages", "pages_failed")


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * (len(ordered) - 1) + 0.5))], 3)


def _read(path: Path) -> list[dict]:
    records = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        return []
    return records


def _union(intervals: list[tuple[float, float]]) -> float:
    """Seconds covered by the intervals (overlaps once)."""
    total, end = 0.0, None
    for start, stop in sorted(intervals):
        if end is None or start > end:
            total, end = total + stop - start, stop
        elif stop > end:
            total, end = total + stop - end, stop
    return total


def split(records: list[dict]) -> dict:
    """The wall time of one turn's trace in model calls, searches, page reads and other tools (SPLIT_KEYS)."""
    spans: dict[str, list[tuple[float, float]]] = {"model_s": [], "search_s": [], "pages_s": [], "other_tools_s": []}
    pages = failed = 0
    for record in records:
        kind, end = record.get("type"), record.get("time")
        seconds = record.get("wall_s") if kind == "call" else record.get("duration_s") if kind == "tool" else None
        if not isinstance(end, (int, float)) or not isinstance(seconds, (int, float)):
            continue
        part = "model_s" if kind == "call" else PARTS.get(str(record.get("name")), "other_tools_s")
        spans[part].append((float(end) - float(seconds), float(end)))
        if part == "pages_s":
            pages += 1
            failed += 0 if record.get("ok") else 1
    return {**{part: round(_union(intervals), 3) for part, intervals in spans.items()},
            "pages": pages, "pages_failed": failed}


def collect(root: Path, days: float) -> dict[str, dict]:
    since = time.time() - days * 86400 if days else 0
    groups: dict[str, dict] = {}
    for path in root.glob("*/*.jsonl"):
        try:
            if path.stat().st_mtime < since:
                continue
        except OSError:
            continue
        records = _read(path)
        head = records[0] if records and records[0].get("type") == "sample" else {}
        group = groups.setdefault(str(head.get("reason") or "unknown"),
                                  {"turns": 0, "calls": [], "turn_s": [], "split": []})
        steps = [r for r in records if r.get("type") == "call" and r.get("kind", "step") == "step"]
        if not steps:
            continue
        group["turns"] += 1
        group["split"].append(split(records))
        group["calls"] += steps
        group["turn_s"].append(sum(float(r.get("wall_s") or 0) for r in steps))
    return groups


def split_summary(group: dict) -> dict:
    """Median and p90 of every SPLIT_KEYS part over the group's turns."""
    rows = group.get("split") or []
    return {key: {"p50": _quantile([row[key] for row in rows], 0.5), "p90": _quantile([row[key] for row in rows], 0.9)}
            for key in SPLIT_KEYS}


def summary(group: dict) -> dict:
    calls = group["calls"]
    durations = [r.get("durations_ns") or {} for r in calls]
    load = sum(d.get("load_duration", 0) for d in durations) / NS
    prefill = sum(d.get("prompt_eval_duration", 0) for d in durations) / NS
    generation = sum(d.get("eval_duration", 0) for d in durations) / NS
    total = load + prefill + generation
    first = [float(r["first_token_s"]) for r in calls if r.get("first_token_s") is not None]
    wall = [float(r["wall_s"]) for r in calls if r.get("wall_s") is not None]
    new = [float(r.get("prefill_new_tokens") if r.get("prefill_new_tokens") is not None
                 else r.get("prompt_eval_count") or 0) for r in calls]
    share = (lambda part: round(part / total, 4) if total else None)
    return {"turns": group["turns"], "calls": len(calls),
            "share_load": share(load), "share_prefill": share(prefill), "share_generation": share(generation),
            "first_token_s": {"p50": _quantile(first, 0.5), "p90": _quantile(first, 0.9)},
            "call_s": {"p50": _quantile(wall, 0.5), "p90": _quantile(wall, 0.9)},
            "turn_s": {"p50": _quantile(group["turn_s"], 0.5), "p90": _quantile(group["turn_s"], 0.9)},
            "new_tokens": {"p50": _quantile(new, 0.5), "p90": _quantile(new, 0.9)}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", default=str(ROOT / "data" / "traces"))
    parser.add_argument("--days", type=float, default=7.0, help="files of the last N days (0 = all)")
    parser.add_argument("--split", action="store_true", help="also the turn time in model, search, pages, other tools")
    args = parser.parse_args(argv)
    groups = collect(Path(args.root), args.days)
    print(json.dumps({name: {**summary(group), **({"split": split_summary(group)} if args.split else {})}
                      for name, group in sorted(groups.items())}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
