"""
`harness_compare.py power`: before a plan, per tasks x seeds, the smallest pass-rate difference the paired report can
call significant and the margin such a run rules out (the model and the numbers: scripts/bench/paired_stats.py).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired_stats as ps  # noqa: E402


def format_power(rows: list[dict], settings: dict, margin: float) -> str:
    level = 100 - settings["alpha"] / settings["comparisons"] * 100
    lines = [f"# Power of the paired report: {settings['comparisons']} comparison(s), alpha {settings['alpha']}, "
             f"power {settings['power']}", "",
             f"Model: control pass rate {settings['base']:.2f}, seed noise {settings['flip']:.2f}, swapped tasks "
             f"{settings['harm']:.2f} (scripts/bench/paired_stats.py). Exact McNemar at the task level, Holm's "
             f"strictest step; interval half-width at {level:.1f}% (normal approximation of the bootstrap).", "",
             "| Tasks | Seeds | Units per arm | Fewest discordant tasks | Smallest detectable difference | Interval +- "
             "| Margin ruled out |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        mde = "none (cannot be significant)" if r["min_discordant"] is None else (
            "none up to the largest possible" if r["mde"] is None else f"{r['mde'] * 100:.0f} points")
        lines.append(f"| {r['tasks']} | {r['seeds']} | {r['units']} | {r['min_discordant'] or '-'} | {mde} | "
                     f"{r['half_width'] * 100:.1f} points | {r['margin'] * 100:.1f} points |")
    pick = ps.chosen_size(rows, margin)
    lines += ["", f"Cheapest size that rules out differences beyond +-{margin * 100:.0f} points "
              f"(probability {settings['power']}, arms truly equal): " + (
        f"{pick['tasks']} tasks x {pick['seeds']} seeds ({pick['units']} units per arm)." if pick else
        "none of the sizes above.")]
    return "\n".join(lines) + "\n"


def int_list(text: str) -> list[int]:
    try:
        values = [int(v) for v in str(text).split(",") if v.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("comma-separated positive integers") from exc
    if not values or any(v < 1 for v in values):
        raise argparse.ArgumentTypeError("comma-separated positive integers")
    return values


def add_parser(sub) -> None:
    power = sub.add_parser("power", help="smallest detectable difference and interval width per tasks x seeds")
    power.add_argument("--tasks", type=int_list, default=[8, 16, 32])
    power.add_argument("--seeds", type=int_list, default=[1, 2, 3])
    power.add_argument("--comparisons", type=int, default=3, help="pairs the report tests (Holm)")
    power.add_argument("--alpha", type=float, default=0.05)
    power.add_argument("--power", type=float, default=0.8)
    power.add_argument("--base", type=float, default=0.5, help="pass rate of the control arm (0-1)")
    power.add_argument("--flip", type=float, default=0.1, help="chance a seed shows the other outcome (0-0.5)")
    power.add_argument("--harm", type=float, default=0.0, help="share of tasks the compared arm loses (0-1)")
    power.add_argument("--margin", type=float, default=0.10, help="pass-rate difference that matters (0-1)")
    power.add_argument("--json")


def command(parser: argparse.ArgumentParser, args) -> int:
    if args.comparisons < 1 or not 0 < args.alpha < 1 or not 0 < args.power < 1 or not 0 <= args.flip < 0.5 \
            or not 0 < args.base < 1 or not 0 <= args.harm <= args.base:
        parser.error("--comparisons >= 1; alpha, power, base in (0, 1); 0 <= flip < 0.5; 0 <= harm <= base")
    settings = {k: getattr(args, k) for k in ("comparisons", "alpha", "power", "base", "flip", "harm")}
    rows = ps.power_table(args.tasks, args.seeds, **settings)
    print(format_power(rows, settings, args.margin), end="")
    if args.json:
        Path(args.json).write_text(json.dumps({"settings": settings, "margin": args.margin, "rows": rows,
                                               "chosen": ps.chosen_size(rows, args.margin)}, indent=2), encoding="utf-8")
    return 0
