"""
The time to a CORRECT result, attempts and checks included (the external review of 2026-11-21): what each final check
costs when it fires and how often its rewrite changed the outcome, the total time and the time-to-correct per kind of
turn, and the speed and GPU share by context size (performance.grow_before_compaction). Measurement only: it reads
read-only copies of the data (turn_cost_sources.py), never starts the engine and never calls a model.

  checks    per check: firings, turns, extra model calls / firing, extra seconds / firing (wall clock from the
            withdrawal to the next withdrawal or the end of the turn: what the turn would not have spent without it),
            model seconds and tokens / firing, how often the code still had to fix the answer after the rewrite
            (fallback: the rewrite did not deliver), the share of words the final answer kept from the withdrawn one
            (turn_cost records only: 1.0 = the rewrite changed nothing), and how many of the fired turns ended correct
  turns     per kind (chat, coding, a person's chat): turns, median / p90 seconds, correct share, and per request
            (all its attempts: regenerations included) the median / p90 time to a correct answer
  context   per num_ctx: model calls, median prompt tokens, tokens/s, first-token seconds, GPU share (turn_cost
            records), and the turns whose context grew
  talks     per talk log: lines, lines a check caught, the kinds, and (talk_cost records) model calls, retry calls and
            seconds per line, and how often the retry still left something to strip

Correct = the turn finished (not stopped, not an error, no step limit), its answer was neither regenerated (hidden)
nor rated down, and a coding turn's last tests passed after its last edit when it changed files.

Usage:
    python scripts/eval/turn_cost_report.py [--data-dir ~/PYTHON CODE/CarlEgid_MCB/data] [--since 2026-11-21]
                                            [--all] [--work DIR] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
for folder in (str(PROJECT_DIR), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import turn_cost_sources as sources  # noqa: E402

DEFAULT_DATA = Path.home() / "PYTHON CODE" / "CarlEgid_MCB" / "data"
GOOD_STATUSES = ("finished",)


def quantile(values: list[float], share: float) -> float | None:
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    return round(values[min(len(values) - 1, int(share * len(values)))], 1) if share < 1 else round(values[-1], 1)


def median(values: list) -> float | None:
    values = [value for value in values if value is not None]
    return round(statistics.median(values), 2) if values else None


def correct(turn: dict) -> bool | None:
    """The turn's outcome (None = unknown: a trace with no run record)."""
    if "status" not in turn:
        return None
    if turn["status"] not in GOOD_STATUSES or turn.get("regenerated") or turn.get("down"):
        return False
    outcome = (turn.get("cost") or {}).get("outcome") or {}
    if turn.get("coding") and outcome.get("tests_ok") is False:
        return False
    return True


def kind_of(turn: dict) -> str:
    if turn.get("source") == "trace":
        return "trace"
    return "coding" if turn.get("coding") else ("person chat" if turn.get("person") else "chat")


def covered(trace: dict, turns: list[dict]) -> bool:
    """The trace's turn is already a run record (same chat, inside the run's time)."""
    return any(turn["conversation"] == trace["conversation"]
               and turn["start"] - 5 <= trace["start"] <= turn["start"] + turn["seconds"] + 5 for turn in turns)


# --------------------------------------------------------------------------- aggregations
def check_table(turns: list[dict]) -> list[dict]:
    table: dict[str, dict] = {}
    for turn in turns:
        for name, entry in ((turn.get("cost") or {}).get("checks") or {}).items():
            row = table.setdefault(name, {"check": name, "fired": 0, "turns": 0, "calls": 0, "wall": [], "model_s": 0.0,
                                          "tokens": 0, "fallback": 0, "same": [], "correct": 0, "judged": 0})
            row["fired"] += entry.get("fired", 0)
            row["turns"] += 1
            row["calls"] += entry.get("calls", 0)
            row["wall"].append(entry.get("wall_s", 0) / max(1, entry.get("fired", 1)))
            row["model_s"] += entry.get("model_s", 0)
            row["tokens"] += entry.get("tokens", 0)
            row["fallback"] += min(entry.get("fallback", 0), entry.get("fired", 0))
            if entry.get("same_as_draft") is not None:
                row["same"].append(entry["same_as_draft"])
            verdict = correct(turn)
            if verdict is not None:
                row["judged"] += 1
                row["correct"] += verdict
    rows = []
    for row in table.values():
        fired = max(1, row["fired"])
        rows.append({"check": row["check"], "fired": row["fired"], "turns": row["turns"],
                     "calls_per_firing": round(row["calls"] / fired, 2), "extra_s_median": median(row["wall"]),
                     "extra_s_p90": quantile(row["wall"], 0.9), "extra_s_total": round(sum(row["wall"]), 1),
                     "model_s_per_firing": round(row["model_s"] / fired, 1),
                     "tokens_per_firing": round(row["tokens"] / fired),
                     "rewrite_failed": round(row["fallback"] / fired, 2),
                     "same_as_draft": median(row["same"]),
                     "correct": f"{row['correct']}/{row['judged']}" if row["judged"] else "-"})
    return sorted(rows, key=lambda row: -row["extra_s_total"])


def turn_table(turns: list[dict]) -> list[dict]:
    rows = []
    for kind in sorted({kind_of(turn) for turn in turns}):
        group = [turn for turn in turns if kind_of(turn) == kind]
        seconds = [turn["seconds"] for turn in group]
        extra = [((turn.get("cost") or {}).get("extra_wall_s") or 0) for turn in group]
        verdicts = [correct(turn) for turn in group]
        judged = [verdict for verdict in verdicts if verdict is not None]
        requests: dict[tuple, list[dict]] = {}
        for turn in group:
            requests.setdefault((turn.get("conversation"), turn.get("request")), []).append(turn)
        to_correct, unresolved = [], 0
        for attempts in requests.values():
            attempts.sort(key=lambda turn: turn["start"])
            if correct(attempts[-1]):
                to_correct.append(sum(turn["seconds"] for turn in attempts))
            elif correct(attempts[-1]) is False:
                unresolved += 1
        rows.append({"kind": kind, "turns": len(group), "median_s": median(seconds), "p90_s": quantile(seconds, 0.9),
                     "checks_share": round(sum(extra) / sum(seconds), 3) if sum(seconds) else None,
                     "turns_with_rewrite": sum(1 for value in extra if value > 0),
                     "correct": f"{sum(judged)}/{len(judged)}" if judged else "-",
                     "requests": len(requests), "to_correct_median_s": median(to_correct),
                     "to_correct_p90_s": quantile(to_correct, 0.9), "requests_not_correct": unresolved})
    return rows


def _bucket(buckets: dict, model: str, size: int) -> dict:
    return buckets.setdefault((str(model or "?"), int(size or 0)),
                              {"calls": 0, "prompt": [], "tps": [], "first": [], "gpu": [], "grown": 0})


def context_table(turns: list[dict]) -> list[dict]:
    """Per (model, num_ctx): the calls' prompt size and speed; the turns that grew to that context."""
    buckets: dict[tuple[str, int], dict] = {}
    for turn in turns:
        cost = turn.get("cost") or {}
        for call in cost.get("call_list") or []:
            bucket = _bucket(buckets, call.get("model") or cost.get("model"), call.get("num_ctx"))
            bucket["calls"] += 1
            bucket["prompt"].append(call.get("prompt_eval_count"))
            bucket["tps"].append(call.get("tokens_per_s"))
            bucket["first"].append(call.get("first_token_s"))
        if "call_list" not in cost and cost.get("num_ctx_max"):        # a turn_cost record: one row per turn
            bucket = _bucket(buckets, cost.get("model"), cost["num_ctx_max"])
            bucket["calls"] += int(cost.get("calls") or 0)
            bucket["tps"].append(cost.get("tokens_per_s"))
            bucket["gpu"].append(cost.get("gpu_share"))
        if cost.get("context_grown") and cost.get("num_ctx_max"):
            _bucket(buckets, cost.get("model") or _first_model(cost), cost["num_ctx_max"])["grown"] += 1
    return [{"model": model, "num_ctx": size, "calls": bucket["calls"], "prompt_tokens_median": median(bucket["prompt"]),
             "tokens_per_s_median": median(bucket["tps"]), "first_token_s_median": median(bucket["first"]),
             "gpu_share_median": median(bucket["gpu"]), "turns_grown_to_it": bucket["grown"]}
            for (model, size), bucket in sorted(buckets.items())]


def _first_model(cost: dict) -> str:
    return next((call.get("model") for call in cost.get("call_list") or [] if call.get("model")), "")


def talk_table(logs: list[dict]) -> list[dict]:
    rows = []
    for log in logs:
        if not log:
            continue
        own = log["own"] or set(log["lines"])          # the log's own speaker: the one its checks are recorded for
        lines = sum(count for speaker, count in log["lines"].items() if speaker in own)
        costs = log["costs"]
        rows.append({"log": "/".join(Path(log["db"]).parts[-3:]), "own_lines": lines, "by_speaker": log["lines"],
                     "lines_with_hits": log["lines_with_hits"],
                     "hit_rate": round(log["lines_with_hits"] / lines, 3) if lines else None,
                     "top_kinds": dict(sorted(log["kinds"].items(), key=lambda item: -item[1])[:8]),
                     "measured_lines": len(costs),
                     "calls_per_line": round(sum(c["calls"] for c in costs) / len(costs), 2) if costs else None,
                     "retry_calls_per_line": round(sum(c["retry_calls"] for c in costs) / len(costs), 2) if costs else None,
                     "seconds_per_line_median": median([c["seconds"] for c in costs]),
                     "retry_s_share": round(sum(c["retry_s"] for c in costs) / max(1e-9, sum(c["seconds"] for c in costs)),
                                            3) if costs else None,
                     "retry_left_something": sum(1 for c in costs if c["left"]) if costs else None})
    return rows


# --------------------------------------------------------------------------- printing
def printed(title: str, rows: list[dict]) -> str:
    if not rows:
        return f"\n== {title}\n(no records)\n"
    keys = list(rows[0])
    cells = [[str(row.get(key, "")) for key in keys] for row in rows]
    widths = [max(len(key), *(len(row[i]) for row in cells)) for i, key in enumerate(keys)]
    lines = [f"\n== {title}", "  ".join(key.ljust(width) for key, width in zip(keys, widths))]
    lines += ["  ".join(cell.ljust(width) for cell, width in zip(row, widths)) for row in cells]
    return "\n".join(lines) + "\n"


def report(data_dir: Path, work: Path, since: float) -> dict:
    names = sources.reason_map()
    run_copies = sources.copies(data_dir, work / "runs", sources.RUN_DBS)
    turns = [turn for path, copy in run_copies for turn in sources.runs(path, copy, names) if turn["start"] >= since]
    traced = [turn for turn in sources.traces(data_dir, names) if turn["start"] >= since and not covered(turn, turns)]
    answers = sources.answers_index([copy for _, copy in run_copies])
    for turn in traced:                   # its answer in the chat: saved (finished), regenerated or rated down later
        flags = sources.judged(answers.get(turn["conversation"], []), turn["start"], turn["start"] + turn["seconds"])
        if flags.pop("answer"):
            turn.update(flags, status="finished")
    talks = [sources.talk_lines(path, copy, since) for path, copy in sources.copies(data_dir, work / "talks",
                                                                                     sources.TALK_DBS)]
    return {"since": datetime.fromtimestamp(since).isoformat(timespec="minutes"), "runs": len(turns),
            "traces": len(traced), "checks_runs": check_table(turns), "checks_traces": check_table(traced),
            "turns": turn_table(turns + traced), "context": context_table(turns + traced), "talks": talk_table(talks)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--since", help="ISO date or time (local), default today 00:00")
    parser.add_argument("--all", action="store_true", help="every record kept")
    parser.add_argument("--work", type=Path, help="folder of the read-only copies (default: a temporary one)")
    parser.add_argument("--json", type=Path, help="also write the report as JSON (never overwritten)")
    args = parser.parse_args(argv)
    if not args.data_dir.is_dir():
        print(f"No data folder: {args.data_dir}", file=sys.stderr)
        return 1
    if args.all:
        since = 0.0
    elif args.since:
        since = datetime.fromisoformat(args.since).timestamp()
    else:
        since = datetime.combine(datetime.now().date(), datetime.min.time()).timestamp()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="turn_cost_") as scratch:
        result = report(args.data_dir, args.work or Path(scratch), since)
    print(f"Since {result['since']}: {result['runs']} run records, {result['traces']} trace files "
          f"({time.monotonic() - started:.1f} s)")
    for title, key in (("Checks (run records)", "checks_runs"), ("Checks (trace files)", "checks_traces"),
                       ("Turns", "turns"), ("Context size", "context"), ("Talks", "talks")):
        print(printed(title, result[key]), end="")
    if args.json:
        if args.json.exists():
            print(f"{args.json} exists: not overwritten", file=sys.stderr)
            return 2
        args.json.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
