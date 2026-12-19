"""
LAB-1's ledger read for the selector (engine/agents/lab/lab_files.py, docs/LAB.md): the evidence it needs and the
regression gate it must never contradict (LAB-2c: ALLOW BY EVIDENCE, step 0 of engine/agents/lab/decision_rule.py).

  A/B verdicts   <data>/lab/<user>/ab/*.json: the newest verdict of a switch and arm decides. "keep" or "no_gain" (a
                 paired A/B: no case worse) PROVES the arm its "on" value turns on: only a proven arm may replace a
                 baseline or be explored. "reject" (some case worse on a quality dimension) bars it. An arm never
                 tested is neither: it is never chosen. A rejected lab.strategy_selector turns the selector off.
                 Route, delegation, team and arena have no setting of their own: their A/B runs on the pseudo-switches
                 lab.strategy_force.<dimension> ("" = not forced), which the isolated engine of scripts/eval/lab_ab.py
                 applies to every coding turn of the arm (plan.forced_arms)
  release gate   <data>/lab/<user>/gates.jsonl: when the last run lost a conquered case, nothing is explored and every
                 measured pick reverts to its baseline (a ledger line) until a gate passes again

Read at most once per CACHE_S per user (a turn reads the cached view: no file is opened on most turns).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.strategy.selector.arms import (
    ARENA, BEST_OF_N, COMPARED, DELEGATION, DIRECT, HARNESS, NONE, PLAN, PLAN_FIRST, ROUTE, SEARCH, TEAM, TREE_SEARCH)

logger = logging.getLogger(__name__)

SELECTOR_SWITCH = "lab.strategy_selector"
ANY = "*"
FORCE = "lab.strategy_force"         # the pseudo-switches: lab.strategy_force.<dimension> = an arm
FORCED_DIMENSIONS = (ROUTE, DELEGATION, TEAM, ARENA)
# A settings switch of an A/B verdict -> (dimension, arm its "on" value turns on; None = the "on" value itself)
SWITCH_ARMS: dict[str, tuple[str, str | None]] = {
    "agent.best_of_n": (SEARCH, BEST_OF_N), "agent.tree_search": (SEARCH, TREE_SEARCH), "agent.harness": (HARNESS, None),
    "agent.plan_gate": (PLAN, PLAN_FIRST), SELECTOR_SWITCH: (ANY, None),
    **{f"{FORCE}.{dimension}": (dimension, None) for dimension in FORCED_DIMENSIONS}}
# The "on" values that switch a strategy off: its arm is then the one without it
SWITCHED_OFF: dict[str, str] = {"agent.best_of_n": NONE, "agent.tree_search": NONE, "agent.plan_gate": DIRECT}
REJECT = "reject"                    # engine/agents/lab/ab.py
PROVING = ("keep", "no_gain")        # engine/agents/lab/ab.py: no case worse
MAX_VERDICTS = 100                   # lab_files.MAX_VERDICTS: every verdict kept
CACHE_S = 60.0


@dataclass
class LedgerView:
    """What the lab's ledger allows: proven and barred arms per dimension, the selector rejected, exploration stopped
    and measured picks reverted."""
    barred: dict[str, set[str]] = field(default_factory=dict)
    proven: dict[str, set[str]] = field(default_factory=dict)
    selector_rejected: str = ""
    explore_stop: str = ""
    revert: str = ""
    reasons: list[str] = field(default_factory=list)

    def barred_in(self, dimension: str) -> set[str]:
        return self.barred.get(dimension, set())

    def proven_in(self, dimension: str) -> set[str]:
        return self.proven.get(dimension, set())


def arm_of(switch: str, on: Any) -> str:
    """The arm a verdict's "on" value turns on ("" = none the selector compares)."""
    dimension, arm = SWITCH_ARMS[switch]
    if switch in SWITCHED_OFF and (on is False or str(on).strip().lower() in ("off", "false", "0")):
        return SWITCHED_OFF[switch]
    found = arm or str(on if on is not None else "").strip().lower()
    return found if found in COMPARED.get(dimension, ()) else ""


def view_of(verdicts: list[dict[str, Any]], last_gate: dict[str, Any] | None) -> LedgerView:
    """The view from the verdicts (newest first) and the last release gate. Pure."""
    view, seen = LedgerView(), set()
    for verdict in verdicts:
        switch = str(verdict.get("switch") or "")
        if switch not in SWITCH_ARMS:
            continue
        dimension = SWITCH_ARMS[switch][0]
        arm = "" if dimension == ANY else arm_of(switch, verdict.get("on"))
        if (switch, arm) in seen or (dimension != ANY and not arm):
            continue
        seen.add((switch, arm))
        decision, ident = verdict.get("decision"), verdict.get("id") or "?"
        if dimension == ANY:
            if decision == REJECT:
                view.selector_rejected = f"the A/B of {switch} was rejected ({ident})"
        elif decision == REJECT:
            view.barred.setdefault(dimension, set()).add(arm)
            view.reasons.append(f"{dimension} {arm}: the A/B of {switch} was rejected ({ident})")
        elif decision in PROVING:
            view.proven.setdefault(dimension, set()).add(arm)
            view.reasons.append(f"{dimension} {arm}: the paired A/B of {switch} gave {decision} ({ident})")
    if last_gate and last_gate.get("ok") is False:
        lost = len(last_gate.get("lost") or [])
        view.explore_stop = view.revert = f"the last release gate lost {lost} conquered case{'s' if lost != 1 else ''}"
    return view


_cache: dict[tuple[str, str], tuple[float, LedgerView]] = {}
_cache_lock = threading.Lock()


def read(data_dir: Path | str | None, user_id: str | None, clock=time.monotonic) -> LedgerView:
    """The user's view, read from the lab's files at most once per CACHE_S. Never raises (an empty view)."""
    if not data_dir:
        return LedgerView()
    key = (str(data_dir), str(user_id or ""))
    now = clock()
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None and now - cached[0] < CACHE_S:
            return cached[1]
    try:
        from engine.agents.lab.lab_files import LabFiles

        files = LabFiles(data_dir, user_id)
        view = view_of(files.verdicts(MAX_VERDICTS), files.last_gate())
    except Exception as exc:
        logger.debug("Lab ledger not read for the strategy selector: %s", exc)
        view = LedgerView()
    with _cache_lock:
        _cache[key] = (now, view)
    return view


def forget() -> None:
    """Tests: the next read() opens the files again."""
    with _cache_lock:
        _cache.clear()
