"""
Where the wall-clock time of a turn goes, phase by phase, and what its selectors picked (measurement only).

The live activity indicator (engine/agents/runs/activity.py) already knows the phase of the turn at every moment; the
ledger of a turn only adds up how long each phase lasted. Every phase change costs one subtraction and one dict
update (no I/O, no lock, no allocation per heartbeat): the phases partition the turn, so their sum is the turn's
elapsed time. The raw phases are grouped into CATEGORIES only when the ledger is read (end of the turn):

  waiting_loading   in the queue, waiting for the GPU, loading the model
  permission        waiting for the user to approve an action (human time, kept apart)
  prefill           the model reading the prompt (until its first token)
  generation        the model thinking / writing
  tools_search      every tool but the test runners (reading, searching the code and the web, editing, shell)
  tests_review      verification, review and the agent's own test runs (TEST_TOOLS)
  compaction        compacting the context
  other             the harness's own work between those

A selector (the arena's hybrid verifier, best-of-N) reports each decision with note_selection: how many candidates
there were, how many were valid (candidate_valid, read generically from the attempt results), and whether the
chosen one was valid. The time of the candidates that were NOT chosen is the turn's failed-attempt time (it
overlaps the phase partition: it is the share of it spent on work that was thrown away).
"""

from __future__ import annotations

from typing import Any, Iterable

CATEGORIES = ("waiting_loading", "permission", "prefill", "generation", "tools_search", "tests_review", "compaction",
              "other")
PHASE_CATEGORIES = {
    "queued": "waiting_loading", "waiting_gpu": "waiting_loading", "loading_model": "waiting_loading",
    "waiting_permission": "permission", "reading_prompt": "prefill", "thinking": "generation", "writing": "generation",
    "verifying": "tests_review", "reviewing": "tests_review", "compacting": "compaction",
}
TOOL_PREFIX = "tool:"
TEST_TOOLS = frozenset({"run_tests", "try_candidates", "mutation_test", "check_app"})
MAX_SELECTIONS = 8             # selector decisions kept per turn
VALID_FLAGS = ("eligible", "valid", "admissible")
INVALID_REASONS = ("ineligible_reason", "rejected_reason", "invalid_reason")


def category_of(phase: str) -> str:
    """The CATEGORIES name of an activity phase."""
    if phase.startswith(TOOL_PREFIX):
        return "tests_review" if phase[len(TOOL_PREFIX):] in TEST_TOOLS else "tools_search"
    return PHASE_CATEGORIES.get(phase, "other")


class PhaseLedger:
    """Seconds per raw activity phase of one turn, plus its selector decisions and failed-attempt time."""

    __slots__ = ("_seconds", "_phase", "_since", "failed_attempts_s", "selections")

    def __init__(self, phase: str, now: float):
        self._seconds: dict[str, float] = {}
        self._phase, self._since = phase, now
        self.failed_attempts_s = 0.0
        self.selections: list[dict] = []

    def switch(self, phase: str, now: float) -> float:
        """The turn entered `phase` at `now` (returns `now`: the hot path keeps one clock read)."""
        seconds = self._seconds
        seconds[self._phase] = seconds.get(self._phase, 0.0) + (now - self._since)
        self._phase, self._since = phase, now
        return now

    def raw(self, now: float) -> dict[str, float]:
        """Seconds per raw phase, the running one counted up to `now`."""
        seconds = dict(self._seconds)
        seconds[self._phase] = seconds.get(self._phase, 0.0) + max(0.0, now - self._since)
        return seconds

    def categories(self, now: float) -> dict[str, float]:
        """Seconds per category (every category present, rounded to 0.1 s)."""
        totals = dict.fromkeys(CATEGORIES, 0.0)
        for phase, seconds in self.raw(now).items():
            totals[category_of(phase)] += seconds
        return {name: round(value, 1) for name, value in totals.items()}

    def summary(self, now: float) -> dict:
        """What the turn statistics keep: seconds per category, failed-attempt seconds, selector decisions."""
        data: dict[str, Any] = {"seconds": self.categories(now)}
        if self.failed_attempts_s:
            data["failed_attempts_s"] = round(self.failed_attempts_s, 1)
        if self.selections:
            data["selections"] = list(self.selections)
        return data

    def add_selection(self, decision: dict, discarded_s: float) -> None:
        if len(self.selections) < MAX_SELECTIONS:
            self.selections.append(decision)
        self.failed_attempts_s += max(0.0, float(discarded_s or 0.0))


# --------------------------------------------------------------------------- #
# Candidates and selector decisions
# --------------------------------------------------------------------------- #

def _getter(candidate: Any):
    if isinstance(candidate, dict):
        return candidate.get
    return lambda key, default=None: getattr(candidate, key, default)


def candidate_valid(candidate: Any) -> bool | None:
    """
    True / False when the candidate's results say it is (in)valid, None when they say nothing. Read generically:
      1. an explicit eligibility of the candidate (eligible / valid / admissible flag, an "eligibility" dict or word,
         a non-empty ineligible / rejected reason) wins;
      2. otherwise from the results every attempt has: not finished or an error = invalid; no change = invalid; a
         failed reproduction test = invalid; tests run = valid only with no failure, no error and at least one pass;
      3. no test and no reproduction ran: None (unknown, never counted as valid).
    """
    get = _getter(candidate)
    for key in VALID_FLAGS:
        flag = get(key, None)
        if isinstance(flag, bool):
            return flag
    eligibility = get("eligibility", None)
    if isinstance(eligibility, dict):
        flag = next((eligibility.get(k) for k in VALID_FLAGS if isinstance(eligibility.get(k), bool)), None)
        if flag is not None:
            return flag
    elif isinstance(eligibility, str) and eligibility.strip():
        return eligibility.strip().lower() in ("eligible", "valid", "admissible", "ok")
    if any(get(key, None) for key in INVALID_REASONS):
        return False
    status = get("status", None)
    if (status is not None and status != "done") or get("error", None):
        return False
    if not (get("files", None) or get("changes", None) or get("diff_lines", 0)):
        return False
    if get("repro_ran", False) and get("repro_passed", None) is False:
        return False
    if get("tests_ran", False):
        return (int(get("tests_failed", 0) or 0) == 0 and int(get("tests_errors", 0) or 0) == 0
                and int(get("tests_passed", 0) or 0) > 0)
    if get("repro_ran", False) and get("repro_passed", None) is True:
        return True
    return None


def selection(selector: str, candidates: Iterable[Any], chosen: Any) -> tuple[dict, float]:
    """The decision record of one selector pick and the seconds of the candidates it discarded."""
    items = list(candidates)
    verdicts = [candidate_valid(item) for item in items]
    numbers = [_getter(item)("number", index + 1) for index, item in enumerate(items)]
    chosen_index = numbers.index(chosen) if chosen in numbers else None
    discarded = sum(float(_getter(item)("duration_s", 0.0) or 0.0) for index, item in enumerate(items)
                    if index != chosen_index)
    decision = {"selector": str(selector or "selector"), "candidates": len(items),
                "valid": sum(1 for v in verdicts if v is True), "unknown": sum(1 for v in verdicts if v is None),
                "chosen": chosen, "chosen_valid": verdicts[chosen_index] if chosen_index is not None else None}
    return decision, discarded


def note_selection(selector: str, candidates: Iterable[Any], chosen: Any) -> dict | None:
    """Records a selector pick in the running turn's ledger (no-op without one). Never raises."""
    try:
        from engine.agents.runs import activity

        tracker = activity.current()
        ledger = getattr(tracker, "ledger", None)
        decision, discarded = selection(selector, candidates, chosen)
        if ledger is not None:
            ledger.add_selection(decision, discarded)
        return decision
    except Exception:                                   # measurement must never break a selector
        return None
