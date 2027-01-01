"""
The analysis of a fold-over design (coding_vs_openhands_design.py): per setting its main effect (on - off) on
resolved, generated tokens, seconds and false done, with an interval, and the plan's decision rule.

The estimate. A task ran with a configuration and with its complement; d = first arm - second arm. In block b
d = sum over the settings of sign[b] * effect + noise, the signs being orthogonal over the blocks: the mean of
sign * d is the setting's own effect, the others cancelling. A task missing one of its two runs is NOT MEASURED: it is
left out and its block's other tasks weigh more, so the blocks keep equal weight and the others still cancel; a block
with no measured pair leaves every effect not estimable (None, never 0).

The interval. engine/maintenance/evaluation/stats.sign_flip_mean: the exact inversion of the sign-flip test, because 16
differences that are -1 / 0 / 1 (resolved, false done) or cut at the cap (seconds) are not normal. The reason it
holds here: which of a task's two runs had the setting on is one flip of a sign when the setting does nothing. The
other settings' effects shift a block's differences away from the centre; they add to the spread, so they can only
widen the interval. For resolved and false done with no run missing its p value is the exact McNemar one. Every
interval is at the plan's confidence split over its settings (Bonferroni): each setting gets one verdict.

The verdict, per setting (thresholds of the plan, fixed before any run):
  not measured  fewer than min_pairs pairs, on resolved, false done or the setting's own metric
  harm          an interval wholly on the bad side for resolved, false done or the setting's own metric
  candidate     the interval of its own metric wholly on the good side, and at most max_resolved_loss fewer resolved
                and max_false_done_rise more false done (point estimates)
  not shown     anything else
Only "candidate" goes on, to a held-out run of its own; no verdict here switches a setting on or is called a win.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from coding_vs_openhands_design import METRICS, signs  # noqa: E402
from engine.maintenance.evaluation import stats  # noqa: E402

NEXT_STEP = ("a candidate is not a win: it was seen on tasks its design had read; it is switched on only after a "
             "held-out run of its own, on the owner's word")


def value(row: dict | None, metric: str) -> float | None:
    """One run's number, None when it was not measured (no row, checks that could not run, no trace, no claim check
    on a turn that ended by itself)."""
    if not row:
        return None
    if metric == "resolved":
        return None if row.get("check_not_run") else float(bool(row.get("passed")))
    if metric == "false_done":
        if row.get("check_not_run"):
            return None
        if row.get("false_done") is None:                # stopped at the cap: no final message, so no false claim
            return 0.0 if row.get("timed_out") else None
        return float(bool(row["false_done"]))
    if metric == "seconds":
        return float(row["seconds"]) if float(row.get("seconds") or 0) > 0 else None
    times = row.get("call_times")
    return float(times["generated"]) if isinstance(times, dict) and times.get("generated") else None


def decision_confidence(plan: dict) -> float:
    """The confidence of every interval: the plan's own, split over its settings with correction bonferroni."""
    confidence, count = float(plan["analysis"]["confidence"]), len(plan["design"]["factors"])
    return 1 - (1 - confidence) / (count if plan["analysis"].get("correction") == "bonferroni" else 1)


def differences(plan: dict, rows: dict[str, dict[str, dict]], metric: str) -> tuple[list[dict], list[str]]:
    """([{block, task, first, second}] of the tasks measured on both arms, the tasks not measured)."""
    pairs, missing = [], []
    for index, block in enumerate(plan["design"]["blocks"]):
        for task in block["tasks"]:
            first, second = (value((rows.get(arm) or {}).get(task), metric) for arm in block["arms"])
            if first is None or second is None:
                missing.append(task)
            else:
                pairs.append({"block": index, "task": task, "first": first, "second": second})
    return pairs, missing


def main_effect(plan: dict, column: list[int], pairs: list[dict], missing: list[str], confidence: float) -> dict:
    """One setting's effect (on - off) on one metric, from the pairs measured."""
    counts = [sum(pair["block"] == index for pair in pairs) for index in range(len(column))]
    found = {"pairs": len(pairs), "not_measured": missing, "effect": None, "ci": None, "p_value": None,
             "confidence": round(confidence, 4)}
    if not all(counts):
        return {**found, "error": "a block has no measured pair: the settings cannot be told apart"}
    weights = [len(pairs) / (len(column) * counts[pair["block"]]) for pair in pairs]
    test = stats.sign_flip_mean([w * column[p["block"]] * (p["first"] - p["second"]) for w, p in zip(weights, pairs)],
                                weights, confidence)
    on = sum(w * (p["first"] if column[p["block"]] > 0 else p["second"]) for w, p in zip(weights, pairs)) / len(pairs)
    return {**found, "effect": round(test["estimate"], 4), "ci": test["ci"] and [round(x, 4) for x in test["ci"]],
            "p_value": round(test["p_value"], 5), "on": round(on, 4), "off": round(on - test["estimate"], 4)}


def _side(effect: dict, metric: str) -> str:
    """'good' / 'bad' when the interval lies wholly on that side of 0, else ''."""
    if not effect["ci"]:
        return ""
    low, high = effect["ci"]
    if low <= 0 <= high:
        return ""
    return "good" if (low > 0) == (METRICS[metric] == "higher") else "bad"


def verdict(plan: dict, metric: str, effects: dict[str, dict]) -> dict:
    """The decision rule on one setting (the module's text): {verdict, why}."""
    limits, watched = plan["thresholds"], dict.fromkeys(("resolved", "false_done", metric))
    short = [name for name in watched if effects[name]["effect"] is None or effects[name]["ci"] is None
             or effects[name]["pairs"] < limits["min_pairs"]]
    if short:
        return {"verdict": "not measured", "why": f"too few measured pairs for {', '.join(short)}"}
    harmed = [name for name in watched if _side(effects[name], name) == "bad"]
    if harmed:
        return {"verdict": "harm", "why": f"the whole interval is on the bad side for {', '.join(harmed)}"}
    if _side(effects[metric], metric) != "good":
        return {"verdict": "not shown", "why": f"the interval of {metric} holds 0"}
    if -effects["resolved"]["effect"] > limits["max_resolved_loss"] + 1e-9:
        return {"verdict": "not shown", "why": f"{metric} improves but too many tasks are lost"}
    if effects["false_done"]["effect"] > limits["max_false_done_rise"] + 1e-9:
        return {"verdict": "not shown", "why": f"{metric} improves but false done rises"}
    return {"verdict": "candidate", "why": f"{metric} improves, resolved and false done within the plan's limits"}


def analyse(plan: dict, rows: dict[str, dict[str, dict]]) -> dict:
    """{"settings": {name: {key, metric, effects, verdict, why}}, "pairs", "next_step"} of the rows measured so far."""
    confidence, columns = decision_confidence(plan), signs(plan)
    data = {metric: differences(plan, rows, metric) for metric in METRICS}
    settings = {}
    for name, factor in plan["design"]["factors"].items():
        effects = {metric: main_effect(plan, columns[name], *data[metric], confidence) for metric in METRICS}
        settings[name] = {"key": factor["key"], "metric": factor["metric"], "effects": effects,
                          **verdict(plan, factor["metric"], effects)}
    return {"settings": settings, "pairs": len(data["resolved"][0]), "next_step": NEXT_STEP}


def thresholds_met(analysis: dict) -> dict[str, bool]:
    """Per setting: may it go to a held-out run (never: is it switched on)."""
    return {f"{name}_candidate": item["verdict"] == "candidate" for name, item in analysis["settings"].items()}


def format_effects(analysis: dict) -> str:
    """One line per setting: its verdict and its four effects with their intervals."""
    def text(effect: dict) -> str:
        if effect["effect"] is None:
            return "not measured"
        span = "no interval" if effect["ci"] is None else f"{effect['ci'][0]:g} to {effect['ci'][1]:g}"
        return f"{effect['effect']:+g} ({span}; {effect['pairs']} pairs)"
    return "\n".join(f"{name} {item['key']}: {item['verdict'].upper()} ({item['why']}); "
                     + "; ".join(f"{metric} {text(effect)}" for metric, effect in item["effects"].items())
                     for name, item in analysis["settings"].items())
