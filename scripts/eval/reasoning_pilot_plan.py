"""
RSN-M2's pre-registered plan made concrete (eval/plans/rsn-m2-pilot.yaml): the 12 problems as task cases, the run
order and the exact worst-case duration. Pure: files in, numbers out; no engine, no model, no GPU.

  problems()      eval/reasoning/pilot/<folder>/ as lab-style task cases (suite "rsn", set "development", the
                  task.yaml "pilot:" block as family / contrast / expected / obvious / pairs_with)
  order()         the runs in their fixed order: seed blocks, problems interleaved by family, the four arms of a
                  problem rotated (every arm first, second, third and last equally often)
  worst_case()    runs x the run's hard limit (the runner kills a run there), plus one warm-up run per session;
                  sessions of at most frozen.session_h
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PLAN_ID = "rsn-m2-pilot"
PILOT_DIR = ROOT / "eval" / "reasoning" / "pilot"
SUITE = "rsn"                                      # scripts/eval/lab_tasks.py EXTRA_SUITES
ARMS = ("D", "N", "A", "G")
FAMILIES = ("batching", "search", "dependency_ordering", "state_transitions")
CONTROL_ARMS = ("G",)                              # a control, never a learning row (RSN-DATA)
WARM_UP_SEED = 41
WARM_UP_ARM = "N"


def load_plan() -> dict[str, Any]:
    """The plan, validated by the evaluation's own checker (a PlanError when missing or invalid)."""
    from engine.maintenance.evaluation import plans

    return plans.load(PLAN_ID)


def plan_digest(plan: dict[str, Any]) -> str:
    from engine.maintenance.evaluation import plans

    return plans.digest(plan)


def case_id(folder: str) -> str:
    return f"task-{SUITE}-{folder}"


def problems(folder: Path = PILOT_DIR) -> list[dict[str, Any]]:
    """Every pilot problem as a task case, in folder-name order."""
    import yaml

    from engine.agents.lab import task_cases

    found = []
    for path in sorted(p for p in folder.iterdir() if (p / "task.yaml").is_file()):
        spec = yaml.safe_load((path / "task.yaml").read_text(encoding="utf-8")) or {}
        pilot = dict(spec.get("pilot") or {})
        found.append({"id": case_id(path.name), "kind": task_cases.KIND_TASK, "suite": SUITE, "task": path.name,
                      "title": str(spec.get("title") or path.name), "set": "development", "reference": True,
                      "content": task_cases.content_hash(path, None),
                      "family": str(pilot.get("family") or ""), "contrast": bool(pilot.get("contrast")),
                      "expected": [str(e) for e in pilot.get("expected") or []],
                      "obvious": str(pilot.get("obvious") or ""), "pairs_with": str(pilot.get("pairs_with") or ""),
                      "source": {"request": str(spec.get("prompt") or "").strip(), "options": {"effort": "normal"}}})
    return found


def interleaved(cases: list[dict]) -> list[dict]:
    """The problems interleaved by family: the first of each family, then the second of each, and so on."""
    by_family = {family: [c for c in cases if c["family"] == family] for family in FAMILIES}
    others = [c for c in cases if c["family"] not in FAMILIES]
    rounds = max((len(group) for group in by_family.values()), default=0)
    found = [group[index] for index in range(rounds) for group in by_family.values() if index < len(group)]
    return found + others


def arm_order(position: int, block: int) -> list[str]:
    shift = (position + block) % len(ARMS)
    return list(ARMS[shift:] + ARMS[:shift])


def order(cases: list[dict], seeds: list[int], arms: tuple[str, ...] = ARMS) -> list[dict[str, Any]]:
    """[{"case", "seed", "arm", "block"}] in the order they run (module docstring); `arms` filters, never reorders."""
    runs = []
    for block, seed in enumerate(seeds):
        for position, case in enumerate(interleaved(cases)):
            runs += [{"case": case["id"], "seed": seed, "arm": arm, "block": block}
                     for arm in arm_order(position, block) if arm in arms]
    return runs


def sessions_needed(runs: int, run_limit_s: float, session_s: float) -> tuple[int, int]:
    """(sessions, runs per session at most): each session starts with its warm-up run, and no run starts unless it
    can end, at its hard limit, within the session."""
    per_session = int(session_s // run_limit_s) - 1
    if per_session < 1:
        raise ValueError("a session is too short for the warm-up and one run")
    return (math.ceil(runs / per_session) if runs else 0), per_session


def worst_case(plan: dict[str, Any], runs: int) -> dict[str, Any]:
    """The exact upper bound of the pilot's duration (the owner's pauses aside): every run killed at its hard limit."""
    frozen = plan["frozen"]
    limit, cap, session_s = float(frozen["run_limit_s"]), float(frozen["budget_s"]), float(frozen["session_h"]) * 3600
    sessions, per_session = sessions_needed(runs, limit, session_s)
    return {"runs": runs, "cap_s": cap, "run_limit_s": limit, "session_h": float(frozen["session_h"]),
            "one_session_s": (runs + 1) * limit if runs else 0.0, "caps_s": runs * cap,
            "sessions": sessions, "runs_per_session": per_session,
            "in_sessions_s": (runs + sessions) * limit, "per_seed_block_s": (runs // max(1, len(frozen["seeds"])) + 1)
            * limit if runs else 0.0}


def clock(seconds: float) -> str:
    """13 h 17 min 30 s."""
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return " ".join(part for part in (f"{hours} h" if hours else "", f"{minutes} min" if minutes else "",
                                      f"{secs} s" if secs else "") if part) or "0 s"
