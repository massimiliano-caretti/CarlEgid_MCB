"""
The long run (TODO.md LAUNCH PLAN L6.3; plan eval/plans/l6-soak.yaml): hours of scripted mixed requests through the
running engine, sampling every SAMPLE_S its resident memory and open file descriptors (from /proc of the engine's
process); at the end the slope of each per hour with a 95 % interval (a bootstrap over hourly blocks), and the share
of failed requests. "Flat" = the interval of the slope reaches 0 or below. Linux (/proc).

    python bench/latency/soak.py --model qwen3.5:4b --hours 72 --pid $(pgrep -f 'engine.main')
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bench.latency.whole_request_bench import VERIFY, CLASSES, ENGINE, _chat, model_digest, send  # noqa: E402

PLAN = "l6-soak"
SAMPLE_S = 300
MIX = ("one_line", "chat_memory", "light_code", "agent_task")


def sample(pid: int) -> dict:
    status = Path(f"/proc/{pid}/status").read_text()
    rss_kb = next(int(line.split()[1]) for line in status.splitlines() if line.startswith("VmRSS:"))
    return {"at": time.time(), "rss_mb": round(rss_kb / 1024, 1), "fds": len(os.listdir(f"/proc/{pid}/fd"))}


def slope(points: list[dict], key: str, blocks: int = 2000) -> dict:
    """Least-squares slope per hour of `key` and its bootstrap 95 % interval over hourly blocks."""
    import numpy as np

    t = np.array([(point["at"] - points[0]["at"]) / 3600 for point in points])
    y = np.array([point[key] for point in points], dtype=float)
    fit = float(np.polyfit(t, y, 1)[0]) if len(points) > 2 else 0.0
    hours = np.floor(t).astype(int)
    groups = [np.where(hours == hour)[0] for hour in np.unique(hours)]
    draw, found = np.random.default_rng(12345), []
    for _ in range(blocks if len(groups) > 2 else 0):
        index = np.concatenate([groups[i] for i in draw.integers(0, len(groups), len(groups))])
        found.append(float(np.polyfit(t[index], y[index], 1)[0]))
    interval = [float(np.quantile(found, 0.025)), float(np.quantile(found, 0.975))] if found else [fit, fit]
    return {"slope_per_h": round(fit, 4), "interval": [round(value, 4) for value in interval]}


def main(argv: list[str] | None = None) -> int:
    from engine.maintenance.evaluation import ledger, plans

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--hours", type=float, default=72)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--run", default="")
    args = parser.parse_args(argv)
    plans.load(PLAN)
    points, failed, sent = [sample(args.pid)], 0, 0
    deadline, next_sample = time.time() + args.hours * 3600, time.time() + SAMPLE_S
    with httpx.Client(verify=VERIFY, timeout=900) as client:
        for cls in itertools.cycle(MIX):
            if time.time() >= deadline:
                break
            chat = _chat(client)
            try:
                send(client, chat, args.model, CLASSES[cls])
            except httpx.HTTPError:
                failed += 1
            finally:
                sent += 1
                client.delete(f"{ENGINE}/api/conversations/{chat}")
            if time.time() >= next_sample:
                points.append(sample(args.pid))
                next_sample += SAMPLE_S
    summary = {"requests": sent, "failed_share": round(failed / max(1, sent), 4),
               "rss": slope(points, "rss_mb"), "fds": slope(points, "fds"), "samples": len(points)}
    ledger.record(PLAN, args.run or f"soak-{time.strftime('%Y%m%d-%H%M')}", {"points": points, "summary": summary},
                  summary, {args.model: model_digest(args.model)})
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
