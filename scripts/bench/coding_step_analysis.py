"""
The analysis of the step replay (coding_step_replay.py) and its power, computed before the plan was fixed.

Steps of one task are not independent, so the unit is the TASK: each gives one number per setting, and the interval is
the exact sign-flip one over the tasks (engine/maintenance/evaluation/stats.sign_flip_mean; no normality assumed). It
is taken at the plan's confidence split over the settings that are run (Bonferroni).

  D agent.decode_diet        cost = log(on / off) of the mean tokens of a write, where an edit that does not apply also
                             costs `failed_edit_tokens` (it must be written again). Guard: `write_share`, the share of
                             the answers that hold a write that applies; and `change`, the changed lines per edit
  T agent.think_budget_carry waste = the share of retries whose first call does not act (another read, no call, an
                             unknown tool), on - off. Also `seconds` until a call that acts, on the draws followed

A task without a measured number in both arms is NOT MEASURED: left out, never zero.

The verdict (thresholds of the plan):
  not measured  fewer than min_tasks tasks
  harm          the interval of the main number, or of a guard, wholly on the bad side
  proved        the interval of the main number wholly on the good side, every guard inside its limit
  not shown     anything else
"""

from __future__ import annotations

import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.maintenance.evaluation import stats  # noqa: E402

ARMS = ("off", "on")
MAIN = {"D": "cost", "T": "waste"}
MEASURES = {"D": ("cost", "write_share", "change", "tokens"), "T": ("waste", "seconds")}
GOOD = {"cost": -1, "waste": -1, "seconds": -1, "write_share": 1, "change": 0, "tokens": -1}   # 0: described only
WRITE_KINDS = ("edit", "write")


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _log_ratio(on: float | None, off: float | None) -> float | None:
    return math.log(on / off) if on and off else None


def _difference(on: float | None, off: float | None) -> float | None:
    return None if on is None or off is None else on - off


def d_numbers(draws: dict[str, list[dict]], failed_edit_tokens: float) -> dict[str, float | None]:
    """One task's numbers for decode_diet from its draws {arm: [{tokens, kind, applied, changed}]}."""
    cost, share, change, tokens = {}, {}, {}, {}
    for arm in ARMS:
        rows = draws.get(arm) or []
        writes = [row for row in rows if row.get("kind") in WRITE_KINDS]
        cost[arm] = _mean([row["tokens"] + (0 if row.get("applied") else failed_edit_tokens) for row in writes])
        share[arm] = _mean([float(bool(row.get("applied"))) for row in rows])
        change[arm] = _mean([float(row.get("changed") or 0) for row in writes if row.get("applied")])
        tokens[arm] = _mean([row["tokens"] for row in rows])
    return {"cost": _log_ratio(cost["on"], cost["off"]), "write_share": _difference(share["on"], share["off"]),
            "change": _log_ratio(change["on"], change["off"]), "tokens": _log_ratio(tokens["on"], tokens["off"])}


def t_numbers(draws: dict[str, list[dict]], _failed: float = 0.0) -> dict[str, float | None]:
    """One task's numbers for think_budget_carry from its draws {arm: [{acts, seconds, finished}]}."""
    waste = {arm: _mean([float(not row["acts"]) for row in draws.get(arm) or []]) for arm in ARMS}
    seconds = {arm: _mean([row["seconds"] for row in draws.get(arm) or [] if row.get("followed")]) for arm in ARMS}
    return {"waste": _difference(waste["on"], waste["off"]), "seconds": _difference(seconds["on"], seconds["off"])}


NUMBERS = {"D": d_numbers, "T": t_numbers}


def by_task(units: list[dict]) -> dict[str, dict[str, list[dict]]]:
    """{task: {arm: draws}} of the measured units of one setting. A unit with an arm missing counts in neither."""
    found: dict[str, dict[str, list[dict]]] = defaultdict(lambda: {arm: [] for arm in ARMS})
    for unit in units:
        if unit.get("status") == "measured" and all(unit["arms"].get(arm) for arm in ARMS):
            for arm in ARMS:
                found[unit["task"]][arm] += unit["arms"][arm]
    return dict(found)


def interval(values: list[float], confidence: float) -> dict:
    if not values:
        return {"n": 0, "estimate": None, "ci": None, "p_value": None}
    return stats.sign_flip_mean(values, confidence=confidence)


def side(result: dict, good: int) -> str:
    """good / bad: the whole interval on that side; '' when it holds zero or there is none."""
    if not good or not result.get("ci"):
        return ""
    low, high = result["ci"]
    if low > 0 or high < 0:
        return "good" if (low > 0) == (good > 0) else "bad"
    return ""


def analyse(setting: str, units: list[dict], thresholds: dict, confidence: float) -> dict:
    """The numbers and the verdict of one setting."""
    tasks = by_task([unit for unit in units if unit.get("setting") == setting])
    per_task = {task: NUMBERS[setting](draws, float(thresholds.get("failed_edit_tokens", 0)))
                for task, draws in sorted(tasks.items())}
    found = {name: interval([row[name] for row in per_task.values() if row[name] is not None], confidence)
             for name in MEASURES[setting]}
    main = found[MAIN[setting]]
    sides = {name: side(found[name], GOOD[name]) for name in MEASURES[setting] if name != "tokens"}
    if main["n"] < int(thresholds[f"min_tasks_{setting}"]):
        verdict = "not measured"
    elif "bad" in sides.values():
        verdict = "harm"
    elif sides[MAIN[setting]] == "good" and _guards(setting, found, thresholds):
        verdict = "proved"
    else:
        verdict = "not shown"
    return {"setting": setting, "verdict": verdict, "confidence": confidence, "numbers": found, "per_task": per_task,
            "units": sum(1 for unit in units if unit.get("setting") == setting and unit.get("status") == "measured")}


def _guards(setting: str, found: dict, thresholds: dict) -> bool:
    if setting != "D":
        seconds = found["seconds"]["estimate"]
        return seconds is not None and seconds <= 0
    share, change = found["write_share"]["estimate"], found["change"]["estimate"]
    return share is not None and share >= -float(thresholds["max_write_loss"]) \
        and change is not None and change >= math.log(float(thresholds["min_change_ratio"]))


# --------------------------------------------------------------------------- #
# Power, by simulation on the recorded steps
# --------------------------------------------------------------------------- #

def power_d(recorded: dict[str, list[tuple[int, int]]], *, per_task: int, draws: int, followed: float, noise: float,
            failed: float, failed_tokens: float, confidence: float, runs: int, seed: int = 1) -> float:
    """The share of simulated replays whose `cost` interval lies below 0. recorded: {task: [(tokens, re-sent
    tokens)]}; `followed`: the part of the re-sent tokens the setting saves; `noise`: the log spread of two answers to
    one request (not in the traces, so assumed: at most the spread inside a task); `failed`: edits that do not apply."""
    rng, hits = np.random.default_rng(seed), 0
    for _ in range(runs):
        numbers = []
        for task in sorted(recorded):
            steps = recorded[task]
            picked = rng.choice(len(steps), min(per_task, len(steps)), replace=False)
            means = {}
            for arm, part in (("off", 0.0), ("on", followed)):
                wanted = np.repeat([steps[i][0] - part * steps[i][1] for i in picked], draws)
                tokens = wanted * np.exp(rng.normal(-noise ** 2 / 2, noise, wanted.size))
                means[arm] = float((tokens + failed_tokens * (rng.random(wanted.size) < failed)).mean())
            numbers.append(math.log(means["on"] / means["off"]))
        hits += side(stats.sign_flip_mean(numbers, confidence=confidence), -1) == "good"
    return hits / runs


def power_t(recorded: dict[str, tuple[int, int, int]], *, draws: int, avoided: float, stops_again: float, tries: int,
            confidence: float, runs: int, seed: int = 1, min_tasks: int = 1) -> float:
    """The same for `waste`. recorded: {task: (stops replayed, retries recorded, of them wasted)}; a task's own rate of
    wasted retries is drawn from its posterior (Jeffreys), so nine small samples are not taken at their word;
    `avoided`: the part of the wasted first calls the setting avoids; `stops_again`: the chance that thinking asked
    again passes the budget again, tried `tries` times."""
    rng, hits = np.random.default_rng(seed), 0
    reached = 1 - (1 - stops_again) ** tries
    for _ in range(runs):
        numbers = []
        for task in sorted(recorded):
            stops, seen, wasted = recorded[task]
            usable = int(rng.binomial(stops, reached))
            if not usable:
                continue
            rate = rng.beta(0.5 + wasted, 0.5 + seen - wasted)
            off, on = rng.binomial(usable * draws, [rate, rate * (1 - avoided)]) / (usable * draws)
            numbers.append(float(on - off))
        if len(numbers) >= min_tasks:
            hits += side(stats.sign_flip_mean(numbers, confidence=confidence), -1) == "good"
    return hits / runs


def least_tasks(confidence: float) -> int:
    """The fewest tasks whose interval can exclude 0 at all: every one of them must then agree."""
    return next(n for n in range(1, 21) if stats.sign_flip_mean([1.0] * n, confidence=confidence)["ci"])


__all__ = ["ARMS", "MAIN", "analyse", "by_task", "d_numbers", "interval", "least_tasks", "power_d", "power_t", "side",
           "t_numbers"]
