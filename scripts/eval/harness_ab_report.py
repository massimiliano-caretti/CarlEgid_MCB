"""
summary.md of the harness A/B: what ran, the pass table per category and overall, the paired comparisons with their
sign-test p-values, time and tokens per task, the verdict (combined ON, or the routing per category), the lean verdict
(arm L against A and B), the minutes the heat and chat pauses took, what the numbers can and cannot support, and the
planner's tasks-per-arm table for other 27B speeds.
"""

from __future__ import annotations

from pathlib import Path

RULE = ("Combined ON only if the combined arm (C, else D) has passes >= A and >= B in EVERY category and loses at "
        "most `tolerance` tasks that A or B solved; otherwise each category is routed to the arm with the most "
        "passes (ties: the lower mean time). Only tasks every arm completed count (paired).")
ROUTING_RULE = ("Each category is routed to the arm with the most passes (ties: the lower mean time). Only tasks every "
                "arm completed count (paired).")
LEAN_RULE = ("Lean matches A only if arm L has passes >= A in EVERY category and loses at most `tolerance` tasks that "
             "A solved. Its distance from B is B's passes minus L's, per category and overall, with the tasks only B "
             "solved; 'A-B gap closed' = (L - A) / (B - A) when B is ahead of A.")


def _cell(stats: dict) -> str:
    return f"{stats['passes']}/{stats['tasks']}"


def _num(value, suffix: str = "") -> str:
    return "-" if value is None else f"{value:.0f}{suffix}"


def pass_table(decision: dict) -> list[str]:
    arms = decision["arms"]
    lines = ["| category | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
    for name, stats in decision["categories"].items():
        lines.append(f"| {name} | " + " | ".join(_cell(stats[a]) for a in arms) + " |")
    overall = decision["overall"]
    lines.append("| **overall** | " + " | ".join(f"**{_cell(overall[a])}**" for a in arms) + " |")
    return lines


def cost_table(decision: dict) -> list[str]:
    lines = ["| arm | mean s / task | mean tokens in | mean tokens out | mean steps |", "|---|---|---|---|---|"]
    for arm, stats in decision["overall"].items():
        lines.append(f"| {arm} | {_num(stats['mean_s'])} | {_num(stats['mean_tokens_in'])} | "
                     f"{_num(stats['mean_tokens_out'])} | {_num(stats['mean_steps'])} |")
    return lines


def pair_lines(decision: dict) -> list[str]:
    lines = ["| pair | tasks | only first solved | only second solved | sign test p (two-sided) |",
             "|---|---|---|---|---|"]
    for pair in decision["pairs"]:
        lines.append(f"| {pair['pair']} | {pair['tasks']} | {', '.join(pair['wins']) or '-'} | "
                     f"{', '.join(pair['losses']) or '-'} | {pair['p_two_sided']} |")
    return lines


def verdict_lines(decision: dict) -> list[str]:
    if not decision["verdicts"]:                          # no combined arm (C / D) in this run: the routing alone
        return routing_lines(decision)
    if decision["combined_on"]:
        return [f"**Combined ON** with arm {decision['combined_arm']}: it matches or beats A and B in every category."]
    lines = ["**Combined not ON.**"]
    for verdict in decision["verdicts"]:
        reasons = []
        if verdict["categories_behind"]:
            reasons.append("behind in " + ", ".join(verdict["categories_behind"]))
        if verdict["tasks_lost"]:
            reasons.append(f"lost {', '.join(verdict['tasks_lost'])} (tolerance {verdict['tolerance']})")
        lines.append(f"- {verdict['arm']}: " + ("; ".join(reasons) or "no complete task"))
    return lines + ([""] if decision["routing"] else []) + routing_lines(decision)


def routing_lines(decision: dict) -> list[str]:
    if not decision["routing"]:
        return []
    return ["Routing per category (most passes, ties to the faster arm):", "", "| category | arm |", "|---|---|",
            *(f"| {name} | {arm} |" for name, arm in decision["routing"].items())]


def lean_lines(lean: dict) -> list[str]:
    """The lean verdict: L against A per category, its distance from B, the overall line."""
    has_b = "behind_B" in lean
    head = "| category | L | A | L vs A |" + (" B | B - L |" if has_b else "")
    lines = [head, "|---|---|---|---|" + ("---|---|" if has_b else "")]
    for row in lean["categories"]:
        tail = f" {row['B']}/{row['tasks']} | {row['behind_B']:+d} |" if has_b else ""
        lines.append(f"| {row['category']} | {row['L']}/{row['tasks']} | {row['A']}/{row['tasks']} | {row['vs_A']} |"
                     + tail)
    if lean["matches_A"]:
        lines += ["", "**Lean matches or beats A** in every category" + (
            f" (tolerance {lean['tolerance']}: lost {', '.join(lean['tasks_lost_to_A'])})"
            if lean["tasks_lost_to_A"] else "") + "."]
    else:
        reasons = (["behind A in " + ", ".join(lean["categories_behind_A"])] if lean["categories_behind_A"] else []) \
            + ([f"lost {', '.join(lean['tasks_lost_to_A'])} that A solved (tolerance {lean['tolerance']})"]
               if lean["tasks_lost_to_A"] else [])
        lines += ["", "**Lean does not match A**: " + "; ".join(reasons) + "."]
    if has_b:
        gap = lean["gap_closed"]
        lines.append(f"Distance from B: B - L = {lean['behind_B']:+d} pass(es) overall (negative: L ahead)"
                     + (f", only B solved {', '.join(lean['only_B_solved'])}" if lean["only_B_solved"] else "")
                     + ("; A-B gap closed: " + (f"{gap:.0%}" if gap is not None else "n/a (B not ahead of A)")) + ".")
    costs = ", ".join(f"{arm} {_num(lean['mean_s'][arm], ' s')} / {_num(lean['mean_tokens_in'][arm])} tokens in"
                      for arm in lean["mean_s"])
    lines.append(f"Mean time and prompt tokens per task: {costs}.")
    return lines


def pause_line(pauses: dict) -> str:
    """How many minutes the heat and chat pauses took (the time the arms could not run)."""
    parts = []
    for kind in ("heat", "chat"):
        found = pauses.get(kind) or {}
        text = f"{kind} {found.get('count', 0)} ({found.get('seconds', 0) / 60:.0f} min)"
        if kind == "heat" and found.get("rule"):
            text += f", {found['rule']}"
        parts.append(text)
    total = sum((pauses.get(k) or {}).get("seconds", 0) for k in ("heat", "chat")) / 60
    return f"Pauses: {'; '.join(parts)}: {total:.0f} min lost to pauses."


def scenario_lines(rows: list[dict]) -> list[str]:
    lines = ["| 27B generation tok/s | prefill tok/s | load s | tasks per arm | arms | blocks of | planned min |",
             "|---|---|---|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {row['decode_tps']} | {row['prefill_tps']} | {row['load_s']} | {row['tasks']} | "
                     f"{', '.join(row['arms'])} | {row['block_size']} | {row['estimate_min']} |")
    return lines


def write_summary(path: Path, summary: dict) -> None:
    decision = summary["decision"]
    lines = [f"# Harness A/B {summary.get('label') or ''}".rstrip(), "",
             f"Ended: {summary['ended']}. Wall clock used {summary['used_s'] / 60:.0f} of "
             f"{summary['budget_s'] / 60:.0f} min, {summary['runs']} run(s).", ""]
    if summary.get("pauses"):
        lines += [pause_line(summary["pauses"]), ""]
    lines += ["## Arms", ""]
    lines += [f"- **{name}** ({arm['kind']}, {arm['model']}): {arm['label']}" for name, arm in summary["arms"].items()]
    if summary["dropped_arms"]:
        lines += ["", "Left out of the comparison:"]
        lines += [f"- {name}: {why}" for name, why in summary["dropped_arms"].items()]
    if summary.get("left_out_tasks"):
        lines += ["", "Tasks not run here: " + ", ".join(f"{k} (missing {', '.join(v)})"
                                                         for k, v in summary["left_out_tasks"].items())]
    lean = decision.get("lean")
    combined = any(arm in decision["arms"] for arm in ("C", "D"))
    lines += ["", "## Decision rule", "", RULE if combined else ROUTING_RULE, ""]
    if "L" in decision["arms"]:
        lines += [LEAN_RULE, ""]
    if decision["complete_tasks"]:
        lines += ["## Passes (complete tasks only)", "", *pass_table(decision), "", "## Paired comparisons", "",
                  *pair_lines(decision), "", "## Time and tokens per task", "", *cost_table(decision), "",
                  "## Verdict", "", *verdict_lines(decision), ""]
        if lean is not None:
            lines += ["## Lean verdict (L against A and B)", "", *lean_lines(lean), ""]
    else:
        lines += ["## Verdict", "", "No task was completed by every arm: nothing can be decided.", ""]
    lines += ["## Statistical strength", "", decision["strength"], ""]
    if decision["incomplete_tasks"]:
        lines += ["Incomplete tasks (left out for every arm): " + ", ".join(decision["incomplete_tasks"]), ""]
    if summary.get("scenarios"):
        lines += ["## Tasks per arm for other 27B speeds (planner, same budget and arms)", "",
                  *scenario_lines(summary["scenarios"]), ""]
    path.write_text("\n".join(lines), encoding="utf-8")
