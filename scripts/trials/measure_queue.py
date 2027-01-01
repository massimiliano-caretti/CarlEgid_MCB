"""
OFF-Q: the queue of what to measure next, printed by `run_all.py --dry-run`. Every trial that judges switches still
waiting for a measurement (eval/off_status.yaml: "waiting for ..." or not listed) is ranked by value / cost to
measure:

  value  a JUDGEMENT, not a measurement, fixed here before any run (2026-12-19): what a switch could improve if the
         rule adopts it. 3 = coding results (the owner's first priority: correct, verified solutions per hour), 2 =
         every chat turn's answer or speed, 1 = the rest (media, training, one feature). A trial's value is the sum
         over its waiting switches.
  cost   the trial's expected minutes (trial_plan.Trial.estimate_min), the GPU time it takes.

The order is a proposal for the owner's next run; a trial's switches are decided by trial_rule.py whatever the order.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
STATUS_FILE = ROOT / "eval" / "off_status.yaml"
VALUE_BY_ITEM = (("B-CODE", 3), ("PC-8", 3), ("PC-1", 3), ("CA-", 3), ("G2", 3),       # coding results
                 ("B-CHAT", 2), ("B-ENGINE", 2), ("E1", 2))                              # every turn
OPEN = ("waiting", "not evaluated")


def statuses(path: Path = STATUS_FILE) -> dict:
    import yaml

    try:
        found = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def status_of(switch: str, known: dict) -> str:
    """The exact entry, else the longest "prefix.*" entry (as engine/maintenance/evaluation/off_features.py)."""
    entry = known.get(switch)
    if not isinstance(entry, dict):
        prefixes = [key for key in known if key.endswith(".*") and switch.startswith(key[:-1])]
        entry = known[max(prefixes, key=len)] if prefixes else {}
    return str((entry or {}).get("status") or "not evaluated yet")


def value_of(trial: Any) -> int:
    return next((value for prefix, value in VALUE_BY_ITEM if str(trial.item).startswith(prefix)), 1)


def queue(trials: list, known: dict | None = None) -> list[dict]:
    """[{trial, waiting, value, cost_min, ratio}] best first (ties: the cheaper first, then the plan's order)."""
    known = statuses() if known is None else known
    rows = []
    for order, trial in enumerate(trials):
        waiting = [switch for switch in trial.switches if status_of(switch, known).startswith(OPEN)]
        if not waiting:
            continue
        value, cost = value_of(trial) * len(waiting), max(float(trial.estimate_min), 1.0)
        rows.append({"trial": trial, "waiting": waiting, "value": value, "cost_min": cost,
                     "ratio": round(value / cost, 3), "order": order})
    return sorted(rows, key=lambda row: (-row["ratio"], row["cost_min"], row["order"]))


def lines(trials: list, known: dict | None = None) -> list[str]:
    rows = queue(trials, known)
    out = ["", "Measure queue (OFF-Q: value / cost to measure; the value is a judgement fixed in "
               "scripts/trials/measure_queue.py, not a measurement; every verdict is trial_rule.py's):"]
    if not rows:
        return out + ["  - nothing waiting"]
    for number, row in enumerate(rows, 1):
        trial = row["trial"]
        out.append(f"  {number:>2}. {trial.id:<22} value {row['value']:>3} / ~{row['cost_min']:g} min = "
                   f"{row['ratio']:.2f}  ({len(row['waiting'])} switch(es) waiting)")
    return out
