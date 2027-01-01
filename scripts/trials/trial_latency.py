"""
Trial latency (scripts/trials/run_all.py): the latency benchmark that has not run (README "Not implemented yet": L2,
bench/latency/whole_request_bench.py, plan l2-whole-request), reduced, and with it server.light_lane (its on_when).
Two staging copies, lane off and lane auto, each: RUNS runs of the one-line question idle and while a coding turn on
qwen3.5:9b holds the GPU (the plan's coding_busy load), the question on qwen3.5:4b.

Pre-registered (the plan's thresholds): server.light_lane = auto is adopted when, lane on, the busy p90 is at most
3 x the idle p90, AND lane on's idle p90 is not more than 10 % above lane off's (the control: an idle question must
not get slower), AND no run failed. Reduced: 3 runs a cell instead of 30 (a p90 of 3 runs is their maximum); the
bench records its runs in the plan's ledger under a run name ending in -reduced: an indication, never a claim.
--runs 30 (run by hand, outside the 5 hours: about an hour) is the plan's full cell, the L2.2 claim's own number.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

ROOT = common.ROOT
TRIAL = "latency"
RUNS = 3
FULL_RUNS = 30                       # the plan's runs per cell (eval/plans/l2-whole-request.yaml): no longer reduced
ARMS = (("lane_off", "server.light_lane=off"), ("lane_on", "server.light_lane=auto"))
MAX_BUSY_OVER_IDLE, MAX_IDLE_REGRESSION = 3.0, 0.10


def last_json(text: str) -> dict:
    """The summary the bench prints last (an indented JSON object)."""
    start = text.rfind("\n{")
    start = 0 if start < 0 and text.startswith("{") else start
    try:
        found = json.JSONDecoder().raw_decode(text[start:].lstrip())[0] if start >= 0 else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def p90(summary: dict, load: str) -> float | None:
    return (summary.get(f"one_line/{load}") or {}).get("total_p90")


def verdict(off: dict, on: dict, evidence: str) -> dict:
    on_idle, on_busy, off_idle = p90(on, "idle"), p90(on, "coding_busy"), p90(off, "idle")
    if None in (on_idle, on_busy, off_idle):
        return vd.row("server.light_lane", TRIAL, "not_measured", "a cell has no runs (see the trial's log)", evidence,
                      "auto")
    ratio = round(on_busy / on_idle, 2) if on_idle else None
    gain = ratio is not None and ratio <= MAX_BUSY_OVER_IDLE
    control = on_idle <= (1 + MAX_IDLE_REGRESSION) * off_idle
    figure = (f"lane on: busy p90 {on_busy:.1f} s = {ratio} x idle {on_idle:.1f} s (needs <= 3); idle p90 off "
              f"{off_idle:.1f} s, on {on_idle:.1f} s (needs not 10 % slower); lane off busy p90 {p90(off, 'coding_busy')}")
    return trial_rule.row("server.light_lane", TRIAL, no_loss=control, gain=gain, figure=figure, evidence=evidence,
                          value="auto")


def run_name(date: str, arm: str, runs: int) -> str:
    """The ledger's run name: "-reduced" below the plan's FULL_RUNS (an indication, never a claim)."""
    return f"trials-{date}-{arm}" + ("" if runs >= FULL_RUNS else "-reduced")


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--busy-model", default="qwen3.5:9b")
    parser.add_argument("--date", required=True)
    parser.add_argument("--runs", type=int, default=RUNS, help=f"runs per cell ({FULL_RUNS}: the claim's own number)")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    from trial_staging import StagingCopy
    out = args.facts.parent
    summaries: dict = {}
    rows: list[dict] = []
    status, text = "failed", ""
    try:
        for arm, setting in ARMS:
            copy = StagingCopy(f"trials-{args.date}-latency-{arm}", [setting, f"ollama.default_model={args.model}"],
                               out / f"{TRIAL}.staging.log")
            why = copy.start()
            if why:
                summaries[arm] = {"error": why}
                continue
            try:
                done = subprocess.run([sys.executable, str(ROOT / "bench" / "latency" / "whole_request_bench.py"),
                                       "--model", args.model, "--busy-model", args.busy_model, "--runs", str(args.runs),
                                       "--classes", "one_line", "--loads", "idle,coding_busy",
                                       "--run", run_name(args.date, arm, args.runs)],
                                      cwd=str(ROOT), env={**os.environ, **copy.env}, capture_output=True,
                                      text=True, timeout=max(900, 300 * args.runs))
                summaries[arm] = last_json(done.stdout) or {"error": f"exit {done.returncode}: {done.stdout[-200:]}"}
            finally:
                copy.stop()
        evidence = f"{TRIAL}.summary.json"
        (out / evidence).write_text(json.dumps(summaries, indent=1), encoding="utf-8")
        rows = [verdict(summaries.get("lane_off") or {}, summaries.get("lane_on") or {}, evidence)]
        status = "passed" if all("error" not in summaries.get(arm, {"error": 1}) for arm, _ in ARMS) else "failed"
        text = rows[0]["reason"]
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        vd.write_trial(out, TRIAL, rows)
        common.write_facts(args.facts, status, {"p90": {arm: {load: p90(s, load) for load in ("idle", "coding_busy")}
                                                         for arm, s in summaries.items()}}, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
