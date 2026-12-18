"""
LAB-1's ledger read for the selector (engine/agents/lab/lab_files.py, docs/LAB.md): the regression gate it must never
contradict.

  A/B verdicts   <data>/lab/<user>/ab/*.json: the newest verdict of a switch decides. "reject" (some case worse on
                 a quality dimension) bars the arm the switch turns on: the selector never explores it nor picks it,
                 whatever the turns measured. A rejected lab.strategy_selector turns the selector itself off.
  release gate   <data>/lab/<user>/gates.jsonl: when the last run lost a conquered case, nothing is explored until a
                 gate passes again (measured choices still apply)

Read at most once per CACHE_S per user (a turn reads the cached view: no file is opened on most turns).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.strategy.selector.arms import BEST_OF_N, HARNESS, PLAN, PLAN_FIRST, SEARCH, TREE_SEARCH

logger = logging.getLogger(__name__)

SELECTOR_SWITCH = "lab.strategy_selector"
ANY = "*"
# A settings switch of an A/B verdict -> (dimension, arm its "on" value turns on; None = the "on" value itself)
SWITCH_ARMS: dict[str, tuple[str, str | None]] = {
    "agent.best_of_n": (SEARCH, BEST_OF_N), "agent.tree_search": (SEARCH, TREE_SEARCH), "agent.harness": (HARNESS, None),
    "agent.plan_gate": (PLAN, PLAN_FIRST), SELECTOR_SWITCH: (ANY, None)}
REJECT = "reject"                    # engine/agents/lab/ab.py
MAX_VERDICTS = 100                   # lab_files.MAX_VERDICTS: every verdict kept
CACHE_S = 60.0


@dataclass
class LedgerView:
    """What the lab's ledger allows: barred arms per dimension, the selector rejected, exploration stopped."""
    barred: dict[str, set[str]] = field(default_factory=dict)
    selector_rejected: str = ""
    explore_stop: str = ""
    reasons: list[str] = field(default_factory=list)

    def barred_in(self, dimension: str) -> set[str]:
        return self.barred.get(dimension, set())


def view_of(verdicts: list[dict[str, Any]], last_gate: dict[str, Any] | None) -> LedgerView:
    """The view from the verdicts (newest first) and the last release gate. Pure."""
    view, seen = LedgerView(), set()
    for verdict in verdicts:
        switch = str(verdict.get("switch") or "")
        if switch in seen or switch not in SWITCH_ARMS:
            continue
        seen.add(switch)
        if verdict.get("decision") != REJECT:
            continue
        dimension, arm = SWITCH_ARMS[switch]
        why = f"the A/B of {switch} was rejected ({verdict.get('id') or '?'})"
        if dimension == ANY:
            view.selector_rejected = why
            continue
        arm = arm or str(verdict.get("on") or "").strip().lower()
        if arm:
            view.barred.setdefault(dimension, set()).add(arm)
            view.reasons.append(f"{dimension} {arm}: {why}")
    if last_gate and last_gate.get("ok") is False:
        lost = len(last_gate.get("lost") or [])
        view.explore_stop = f"the last release gate lost {lost} conquered case{'s' if lost != 1 else ''}"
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
