"""
The decision rule of the harness A/B, from the graded rows (one per task x arm).

Only COMPLETE tasks count: tasks every compared arm ran to a grade (a run cut by the deadline, aborted for a chat or
invalid by its traces leaves the task out for everybody), so every comparison is paired on the same tasks.

    per category and overall   passes of each arm; mean seconds and tokens per task
    paired C vs A, C vs B      tasks only C solved (wins) and tasks only the other solved (losses); the exact
                               two-sided sign test on them (= exact McNemar): p = P(a split this uneven | no difference)
    COMBINED ON                for the combined arm (C, or D when C fails the rule and D passes it): in EVERY category
                               passes(combined) >= passes(A) and >= passes(B), and at most `tolerance` distinct tasks
                               that A or B solved and the combined arm did not (default 0: no task lost)
    otherwise                  a routing table: per category the arm with the most passes (ties: the lower mean seconds)
    LEAN (arm L present)       L vs A and L vs B paired; per category: does L match or beat A, and how many passes
                               behind B it stays; the tasks A solved and L did not (harness_ab_lean.lean_verdict)

The statistical strength is stated with the numbers: with n discordant tasks the smallest possible two-sided p is
2 / 2^n, so fewer than 6 discordant tasks can never reach p < 0.05, whatever they say.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))

from harness_ab_lean import LEAN_ARM, lean_verdict  # noqa: E402
from paired_stats import mcnemar_exact  # noqa: E402

GRADED = "graded"
COMBINED_CANDIDATES = ("C", "D")
BASELINES = ("A", "B")
ALPHA = 0.05


def _mean(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def complete_tasks(rows: list[dict], arms: list[str]) -> list[str]:
    """Tasks with a graded row for every arm (the first graded row of each pair counts), in first-seen order."""
    graded: dict[str, set[str]] = {}
    order: list[str] = []
    for row in rows:
        if row.get("status") == GRADED:
            graded.setdefault(row["task"], set()).add(row["arm"])
            if row["task"] not in order:
                order.append(row["task"])
    return [task for task in order if set(arms) <= graded[task]]


def outcome_table(rows: list[dict], arms: list[str], tasks: list[str]) -> dict[str, dict[str, dict]]:
    """task -> arm -> its graded row (the first one)."""
    table: dict[str, dict[str, dict]] = {task: {} for task in tasks}
    for row in rows:
        if row.get("status") == GRADED and row["task"] in table and row["arm"] in arms:
            table[row["task"]].setdefault(row["arm"], row)
    return table


def min_discordant_for(alpha: float = ALPHA) -> int:
    """The fewest discordant tasks (all one way) whose two-sided sign test can reach p < alpha."""
    n = 1
    while 2 / 2 ** n >= alpha:
        n += 1
    return n


def paired(table: dict[str, dict[str, dict]], first: str, second: str) -> dict:
    wins = [t for t, by in table.items() if by[first]["passed"] and not by[second]["passed"]]
    losses = [t for t, by in table.items() if by[second]["passed"] and not by[first]["passed"]]
    return {"pair": f"{first} vs {second}", "tasks": len(table), "wins": wins, "losses": losses,
            "p_two_sided": round(mcnemar_exact(len(wins), len(losses)), 4)}


def arm_stats(table: dict[str, dict[str, dict]], arm: str, tasks: list[str]) -> dict:
    rows = [table[t][arm] for t in tasks]
    return {"passes": sum(1 for r in rows if r["passed"]), "tasks": len(rows),
            "mean_s": _mean([r.get("seconds") for r in rows]),
            "mean_tokens_in": _mean([r.get("tokens_in") for r in rows]),
            "mean_tokens_out": _mean([r.get("tokens_out") for r in rows]),
            "mean_steps": _mean([r.get("steps") for r in rows])}


def by_category(table: dict[str, dict[str, dict]], arms: list[str], categories: dict[str, str]) -> dict[str, dict]:
    result = {}
    names = [c for c in dict.fromkeys(categories[t] for t in table)]
    for name in names:
        tasks = [t for t in table if categories[t] == name]
        result[name] = {arm: arm_stats(table, arm, tasks) for arm in arms}
    return result


def combined_verdict(cats: dict[str, dict], table: dict[str, dict[str, dict]], combined: str,
                     baselines: list[str], tolerance: int) -> dict:
    behind = [name for name, stats in cats.items()
              if any(stats[combined]["passes"] < stats[base]["passes"] for base in baselines)]
    lost = sorted({t for t, by in table.items() if not by[combined]["passed"]
                   and any(by[base]["passed"] for base in baselines)})
    return {"arm": combined, "on": not behind and len(lost) <= tolerance, "categories_behind": behind,
            "tasks_lost": lost, "tolerance": tolerance}


def routing(cats: dict[str, dict], arms: list[str]) -> dict[str, str]:
    """Per category the arm with the most passes; ties go to the lower mean seconds, then the arms' order."""
    choice = {}
    for name, stats in cats.items():
        ranked = sorted(arms, key=lambda a: (-stats[a]["passes"], stats[a]["mean_s"] or float("inf"), arms.index(a)))
        choice[name] = ranked[0]
    return choice


def strength_note(pairs: list[dict], tasks: int, alpha: float = ALPHA) -> str:
    needed = min_discordant_for(alpha)
    parts = [f"{tasks} complete task(s). A two-sided sign test needs at least {needed} discordant tasks, all in one "
             f"direction, to reach p < {alpha}."]
    for pair in pairs:
        n = len(pair["wins"]) + len(pair["losses"])
        verdict = "significant" if pair["p_two_sided"] < alpha else "not significant"
        parts.append(f"{pair['pair']}: {len(pair['wins'])} win(s), {len(pair['losses'])} loss(es) on {n} discordant "
                     f"task(s), p = {pair['p_two_sided']} ({verdict}).")
    parts.append("A non-significant result means the run cannot tell the arms apart, not that they are equal; the "
                 "rule below is a pre-declared decision on what was observed, not a proof.")
    return " ".join(parts)


def decide(rows: list[dict], arms: list[str], categories: dict[str, str], tolerance: int = 0) -> dict:
    """The whole decision: complete tasks, per-category and overall stats, paired tests, the verdict or routing."""
    tasks = complete_tasks(rows, arms)
    table = outcome_table(rows, arms, tasks)
    cats = by_category(table, arms, categories) if tasks else {}
    overall = {arm: arm_stats(table, arm, tasks) for arm in arms} if tasks else {}
    baselines = [b for b in BASELINES if b in arms]
    candidates = [c for c in COMBINED_CANDIDATES if c in arms]
    pairs = [paired(table, c, b) for c in candidates for b in baselines] if tasks else []
    if tasks and LEAN_ARM in arms:
        pairs += [paired(table, LEAN_ARM, b) for b in baselines]
    verdicts = [combined_verdict(cats, table, c, baselines, tolerance) for c in candidates] if tasks and baselines else []
    chosen = next((v for v in verdicts if v["on"]), None)
    incomplete = sorted({r["task"] for r in rows} - set(tasks))
    return {"arms": arms, "complete_tasks": tasks, "incomplete_tasks": incomplete, "overall": overall,
            "categories": cats, "pairs": pairs, "verdicts": verdicts,
            "combined_on": bool(chosen), "combined_arm": chosen["arm"] if chosen else None,
            "routing": {} if chosen or not tasks else routing(cats, arms),
            "lean": lean_verdict(cats, overall, table, arms, tolerance) if tasks else None,
            "strength": strength_note(pairs, len(tasks)) if tasks else "no complete task: nothing can be concluded"}
