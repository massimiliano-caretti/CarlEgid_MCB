"""
The long run (TODO.md LAUNCH PLAN L6.3; plan eval/plans/l6-soak-v2.yaml): hours of scripted mixed requests through the
running engine, sampling every SAMPLE_S its resident memory and open file descriptors (from /proc of the engine's
process); at the end the slope of each per hour with a 95 % interval (a bootstrap over hourly blocks), and the share
of failed requests. "Flat" = the interval of the slope reaches 0 or below. Linux (/proc).

It writes chats, so it runs on a STAGING engine (it refuses the live one unless --allow-live) and yields the GPU to the
live CarlEgid (scripts/bench/live_chat_guard.py): while someone chats there it pauses, the pause is recorded and added
to the deadline (the engine still gets --hours of use), and a request a live chat overlapped is "yielded", never
failed. Ctrl+C / SIGTERM records what was sampled so far as <run>-partial. --dry-run samples the process once, checks
the engine and the model and sends nothing.

    CARLEGID_ENGINE=https://127.0.0.1:8783 CARLEGID_AUTHORITY=<staging>/data/tls/authority/authority.pem \
        python bench/latency/soak.py --model qwen3.5:4b --hours 72 --pid <the staging engine's pid>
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
from live_chat_guard import LiveChatGuard, NoGuard, bench_guard, live_chats, live_engine_problem, stop_on_sigterm  # noqa: E402  (scripts/bench)

PLAN = "l6-soak-v2"
SAMPLE_S = 300
# MIX v2: v1's agent_task needs the domain agents (off since 2026-11-28): a computation through the calculator instead
REQUESTS = {**CLASSES, "tool_task": "calcola la media di 3, 5, 7, 11 e 13 con lo strumento di calcolo"}
MIX = ("one_line", "chat_memory", "light_code", "tool_task")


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


def one_request(client: httpx.Client, guard: LiveChatGuard | NoGuard, model: str, cls: str) -> str:
    """'ok', 'failed' or 'yielded' (a live chat overlapped it: never a failure)."""
    guard.wait_idle()
    guard.run_started()
    chat, ok = _chat(client), True
    try:
        send(client, chat, model, REQUESTS[cls])
    except httpx.HTTPError:
        ok = False
    finally:
        client.delete(f"{ENGINE}/api/conversations/{chat}")
    return "yielded" if guard.run_ended()["contended"] else "ok" if ok else "failed"


def main(argv: list[str] | None = None) -> int:
    from engine.maintenance.evaluation import ledger, plans

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--hours", type=float, default=72)
    parser.add_argument("--pid", type=int, required=True, help="the engine's process (the staging one)")
    parser.add_argument("--run", default="")
    parser.add_argument("--dry-run", action="store_true", help="sample once, check the engine and the model; send nothing")
    parser.add_argument("--allow-live", action="store_true", help="run on the live engine (writes into its data)")
    args = parser.parse_args(argv)
    if (problem := live_engine_problem(ENGINE)) and not args.allow_live:
        print(problem, file=sys.stderr)
        return 2
    plans.load(PLAN)
    points = [sample(args.pid)]
    counts = {"ok": 0, "failed": 0, "yielded": 0}
    stop_on_sigterm()
    guard, partial = NoGuard(), ""                 # the real guard starts after --dry-run
    with httpx.Client(verify=VERIFY, timeout=900) as client:
        if args.dry_run:
            print(json.dumps({"engine": ENGINE, "profile": client.get(f"{ENGINE}/api/features").json().get("profile"),
                              "pid_sample": points[0], "model_digest": model_digest(args.model) or "NOT INSTALLED",
                              "live_chats_now": len(live_chats()), "mix": MIX, "hours": args.hours,
                              "samples_planned": int(args.hours * 3600 / SAMPLE_S)}, indent=1))
            return 0
        started, next_sample = time.time(), time.time() + SAMPLE_S
        guard = bench_guard(ENGINE)                # nothing to yield to with --allow-live on the live engine
        try:
            for cls in itertools.cycle(MIX):
                if time.time() >= started + args.hours * 3600 + (guard.summary() or {}).get("paused_s", 0):
                    break
                counts[one_request(client, guard, args.model, cls)] += 1
                if time.time() >= next_sample:         # one sample, even after a long pause for a live chat
                    points.append(sample(args.pid))
                    next_sample = time.time() + SAMPLE_S
        except KeyboardInterrupt:
            partial = "-partial"
            print("stopped: recording what was sampled so far", flush=True)
        finally:
            guard.close()
    counted = counts["ok"] + counts["failed"]
    summary = {"requests": sum(counts.values()), **counts, "failed_share": round(counts["failed"] / max(1, counted), 4),
               "rss": slope(points, "rss_mb"), "fds": slope(points, "fds"), "samples": len(points),
               "live": guard.summary(), "stopped_early": bool(partial)}
    ledger.record(PLAN, (args.run or f"soak-{time.strftime('%Y%m%d-%H%M')}") + partial,
                  {"points": points, "summary": summary}, summary, {args.model: model_digest(args.model)})
    print(json.dumps(summary, indent=1))
    return 130 if partial else 0


if __name__ == "__main__":
    raise SystemExit(main())
