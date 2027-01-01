"""
Arm L of the harness A/B: CarlEgid's coding agent with its lean harness profile (agent.harness: lean for that turn
only, sent as the chat request's own `harness` field; engine/agents/strategy/harness_profile.py), on today's model.

The proof that the lean path ran, from each run's own records (never from the request that was sent):
    run.json    the Run page of the turn (scripts/bench/coding_bench_turns.collect_run_data): its state part
                "harness" (harness_choice.mark_turn: the profile the turn ran with), else the timeline decision
                "harness" (strategy_overrides._choose_harness: "lean harness profile")
    traces      the tools offered to the model's step requests: a lean turn offers only the lean set
                (harness_profile.LEAN_TOOLS), so a tool that only the full harness sends (FULL_ONLY_TOOLS: find_tools,
                delegate_task, update_todos, ...) proves the full path ran
A row whose records disagree is "invalid" and the arm leaves the A/B at its first task.

The lean verdict (the question of this arm): per category, does L match or beat A (CarlEgid today), and how far is
it from B (the pure pi harness)? Overall: the tasks A solved and L lost, the tasks only B solved, and the share of
the A-B gap that L closes, with the paired sign tests L vs A and L vs B.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from engine.agents.strategy.harness_profile import FULL, LEAN, LEAN_TOOLS  # noqa: E402

LEAN_ARM, TODAY_ARM, HARNESS_ARM = "L", "A", "B"
# Tools the full coding harness offers and the lean one never does (seen in every full turn of the 22/11 run)
# recall_context is the virtual context's own tool (archived outputs come back by their handle), offered in both
# profiles whenever that context archives: not a mark of the full harness (the live run of 23/11 dropped L for it)
FULL_ONLY_TOOLS = frozenset({"find_tools", "delegate_task", "update_todos", "update_working_memory",
                             "try_candidates"}) - LEAN_TOOLS

__all__ = ["FULL", "LEAN", "LEAN_TOOLS", "FULL_ONLY_TOOLS", "run_profile", "read_run_profile", "profile_problem",
           "gap_closed", "lean_verdict"]


# --------------------------------------------------------------------------- #
# What the run's records say
# --------------------------------------------------------------------------- #

def run_profile(view: dict | None) -> str | None:
    """The harness profile a turn ran with, from its Run page data (None = not recorded)."""
    if not isinstance(view, dict):
        return None
    part = (view.get("state") or {}).get("harness")
    if isinstance(part, dict) and part.get("profile"):
        return str(part["profile"])
    decided = [e for e in view.get("timeline") or [] if isinstance(e, dict) and e.get("kind") == "decision"
               and e.get("type") == "harness" and e.get("harness")]
    return str(decided[-1]["harness"]) if decided else None


def read_run_profile(artifacts: Path) -> str | None:
    """run_profile of the run.json saved in a run's artifacts folder (None = missing or unreadable)."""
    try:
        return run_profile(json.loads((artifacts / "run.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def profile_problem(wanted: str, seen: str | None, tool_names: set[str]) -> str:
    """"" when the records prove the wanted profile ran; else why the row does not measure the arm."""
    if seen is None:
        return "the run record does not say which coding harness ran (no harness part in run.json)"
    if seen != wanted:
        return f"the turn ran the {seen} harness, the arm needs {wanted} (the request's harness field not applied?)"
    leaked = sorted(set(tool_names) & FULL_ONLY_TOOLS) if wanted == LEAN else []
    if leaked:
        return f"a lean turn was offered full-harness tools: {', '.join(leaked)}"
    return ""


# --------------------------------------------------------------------------- #
# The lean verdict
# --------------------------------------------------------------------------- #

def _passes(cats: dict[str, dict], name: str, arm: str) -> int:
    return cats[name][arm]["passes"]


def gap_closed(lean: int, today: int, harness: int) -> float | None:
    """The share of the A-B gap L closes ((L - A) / (B - A)); None when B is not ahead of A."""
    return round((lean - today) / (harness - today), 2) if harness > today else None


def lean_verdict(cats: dict[str, dict], overall: dict[str, dict], table: dict[str, dict[str, dict]],
                 arms: list[str], tolerance: int = 0) -> dict | None:
    """L against A (match or beat, per category) and its distance from B; None without L and A among the arms."""
    if LEAN_ARM not in arms or TODAY_ARM not in arms or not cats:
        return None
    has_b = HARNESS_ARM in arms
    rows = []
    for name in cats:
        lean, today = _passes(cats, name, LEAN_ARM), _passes(cats, name, TODAY_ARM)
        row = {"category": name, "L": lean, "A": today, "tasks": cats[name][LEAN_ARM]["tasks"],
               "vs_A": "beats" if lean > today else "matches" if lean == today else "behind"}
        if has_b:
            row.update(B=_passes(cats, name, HARNESS_ARM), behind_B=_passes(cats, name, HARNESS_ARM) - lean)
        rows.append(row)
    lost = sorted(t for t, by in table.items() if by[TODAY_ARM]["passed"] and not by[LEAN_ARM]["passed"])
    behind = [r["category"] for r in rows if r["vs_A"] == "behind"]
    total = {arm: overall[arm]["passes"] for arm in (TODAY_ARM, LEAN_ARM, HARNESS_ARM) if arm in overall}
    result = {"matches_A": not behind and len(lost) <= tolerance, "categories_behind_A": behind,
              "tasks_lost_to_A": lost, "tolerance": tolerance, "categories": rows, "passes": total,
              "mean_s": {arm: overall[arm]["mean_s"] for arm in total},
              "mean_tokens_in": {arm: overall[arm]["mean_tokens_in"] for arm in total}}
    if has_b:
        result["only_B_solved"] = sorted(t for t, by in table.items()
                                         if by[HARNESS_ARM]["passed"] and not by[LEAN_ARM]["passed"])
        result["behind_B"] = total[HARNESS_ARM] - total[LEAN_ARM]
        result["gap_closed"] = gap_closed(total[LEAN_ARM], total[TODAY_ARM], total[HARNESS_ARM])
    return result
