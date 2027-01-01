"""
Harness profile chosen from measurements (agent.harness: auto): full or lean per model and kind of coding task.

Measurement (always on, nothing sent to a model changes): every finished CODING turn is counted once for its model on
this machine, under its kind of coding task (bug | change: engine/agents/strategy/strategy_overrides.py task_kind) and the
harness profile it ran with (full | lean, whoever chose it: agent.harness, the request, an override or auto):

  passed / failed    the same outcome rule as the model x task table (engine/llm/catalogue/model_tasks.py turn_result: stuck,
                     step limit, failing last tests, invalid tool calls and tool errors of engine/agents/strategy/route_outcomes.py
                     count as failures; user stops, questions and engine errors are not counted)
  unverified         a turn that finished without a failure and without passing tests after its last change: counted
                     apart ("unverified", "rejected" once amended), never a pass nor a failure, outside the rates
  time               for a passed turn whose last test run passed (a verified change): the seconds from the start of
                     the turn to its end; the last MAX_TIMES per profile are kept (median)

The counts live in data/harness_outcomes.json keyed "model|machine" (machine = GPU memory class, as the other measured
stores: engine/agents/strategy/strategy_budget/ current_machine).

Choice (agent.harness: auto, or a request / override asking for auto), the better measured score wins, and lean only
when the evidence says so (anything short of it keeps full, the "no decision" default):
  1. pass rate first, by a one-sided Fisher exact test on the 2x2 table of passed / failed turns of the two profiles
     (exact at any sample size, no normal approximation): lean wins when the probability of a lead at least as
     large as its own, if both profiles had the same pass rate, is below RATE_ALPHA (0.05: 95 % one-sided
     confidence); full wins when its own lead passes the same test; otherwise the two rates are a tie. At 8 turns
     each, 8/8 against 7/8 (p = 0.50) and 8/8 against 5/8 (p = 0.10) are ties, 8/8 against 4/8 (p = 0.04) is not:
     the difference needed shrinks as the turns grow (audit 2026-10-29, I220: one outcome at the minimum sample used
     to pick lean);
  2. on a tie, and only when lean's measured pass rate is not below full's, the median time to a verified change
     (lower is better): lean wins when its median is lower by more than NOISE_Z standard errors of the difference
     of the two medians, each from its own measured spread (sigma = 1.4826 x the median absolute deviation, standard
     error of a median = 1.2533 x sigma / sqrt(n)); with fewer than MIN_TIMES times per profile the times are not
     compared; otherwise full is kept;
  3. on the turn's kind of coding task when both profiles have at least MIN_SAMPLES counted turns there (the threshold
     of the model card), else on all the coding turns of the model when both have enough there;
  4. otherwise full (exactly as agent.harness: full) with "not enough samples" as the reason.
NOISE_Z = 1 (one standard error) for the times. The test's probabilities and the time margin are in the evidence of the
decision. These are observational counts (the requests of the two profiles differ), not a controlled experiment.
The choice and its evidence are a "harness" decision of the run (Run page). A lean turn chosen here keeps the turn's
verification level: tests and fix rounds are never cut by the choice (only an explicit lean caps them). Nothing is
explored automatically: the counts come only from the turns the user ran, with whatever profile was chosen.

Later signals amend a counted turn exactly as in the model x task table (engine/llm/catalogue/model_tasks.py amend_run): when the
user regenerates the answer or undoes the turn's file changes, a counted pass becomes a failure (once per turn) and its
time to a verified change is withdrawn. The turn's run keeps what was counted (task_state part OUTCOME_PART).
"""

from __future__ import annotations

import json
import logging
import math
import os
import statistics
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

STATS_FILE = "harness_outcomes.json"
PART = "harness"
OUTCOME_PART = "harness_outcome"
FULL, LEAN = "full", "lean"
PROFILES = (FULL, LEAN)
MAX_TIMES = 30
MAX_ENTRIES = 300
NOISE_Z = 1.0          # standard errors a difference of median times must exceed to count (module docstring)
RATE_ALPHA = 0.05      # one-sided Fisher exact test of the pass rates: the lead must be below this chance (docstring)
MIN_TIMES = 2          # times per profile needed to compare the medians
ALL = "all"


def min_samples() -> int:
    from engine.llm.catalogue.model_tasks import MIN_SAMPLES

    return MIN_SAMPLES


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

class HarnessStatsStore:
    """Passed / failed turns and times per "model|machine", kind of coding task and profile (thread-safe JSON)."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data: dict[str, dict] | None = None

    def _load(self) -> dict[str, dict]:
        if self._data is None:
            self._data = {}
            if self.path is not None and self.path.is_file():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    self._data = data.get("entries", {}) if isinstance(data, dict) else {}
                except (OSError, ValueError) as exc:
                    logger.warning("Harness outcomes not read (%s): starting again", exc)
        return self._data

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"version": 1, "entries": self._data}, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as exc:
            logger.warning("Harness outcomes not saved: %s", exc)

    def record(self, model: str, machine: str, kind: str, profile: str, success: bool | None,
               seconds: float | None = None) -> None:
        """success: True / False, None = unverified (counted apart, outside the rates)."""
        if not model or not kind or profile not in PROFILES:
            return
        with self._lock:
            data = self._load()
            entry = data.setdefault(f"{model}|{machine}", {"model": model, "machine": machine, "kinds": {}})
            bucket = entry["kinds"].setdefault(kind, {}).setdefault(profile, {"ok": 0, "failed": 0, "times": []})
            key = "unverified" if success is None else "ok" if success else "failed"
            bucket[key] = int(bucket.get(key) or 0) + 1
            if success and seconds is not None and seconds >= 0:
                bucket["times"] = (list(bucket.get("times") or []) + [round(float(seconds), 1)])[-MAX_TIMES:]
            entry["updated_at"] = time.time()
            if len(data) > MAX_ENTRIES:
                for name in sorted(data, key=lambda k: data[k].get("updated_at", 0))[:len(data) - MAX_ENTRIES]:
                    data.pop(name, None)
            self._save()

    def amend(self, model: str, machine: str, kind: str, profile: str, seconds: float | None = None,
              unverified: bool = False) -> None:
        """A turn counted as passed turned out to be a failure (regenerated, reverted): its time is withdrawn too.
        An unverified turn becomes "rejected" (kept apart: see model_tasks.py)."""
        with self._lock:
            entry = self._load().get(f"{model}|{machine}")
            bucket = ((entry or {}).get("kinds") or {}).get(kind, {}).get(profile)
            if bucket is None:
                return
            if unverified:
                bucket["unverified"] = max(0, int(bucket.get("unverified") or 0) - 1)
                bucket["rejected"] = int(bucket.get("rejected") or 0) + 1
                entry["updated_at"] = time.time()
                self._save()
                return
            bucket["ok"] = max(0, int(bucket.get("ok") or 0) - 1)
            bucket["failed"] = int(bucket.get("failed") or 0) + 1
            if seconds is not None:
                times, value = list(bucket.get("times") or []), round(float(seconds), 1)
                for index in range(len(times) - 1, -1, -1):     # the latest occurrence: the one this turn added
                    if times[index] == value:
                        del times[index]
                        break
                bucket["times"] = times
            entry["updated_at"] = time.time()
            self._save()

    def buckets(self, model: str, machine: str) -> dict[str, dict[str, dict]]:
        """kind -> profile -> {ok, failed, times} (copies), plus ALL = every kind summed."""
        with self._lock:
            kinds = json.loads(json.dumps((self._load().get(f"{model}|{machine}") or {}).get("kinds") or {}))
        total: dict[str, dict] = {}
        for per_profile in kinds.values():
            for profile, bucket in per_profile.items():
                into = total.setdefault(profile, {"ok": 0, "failed": 0, "times": []})
                into["ok"] += int(bucket.get("ok") or 0)
                into["failed"] += int(bucket.get("failed") or 0)
                into["times"] += list(bucket.get("times") or [])
                for key in ("unverified", "rejected"):
                    if bucket.get(key):
                        into[key] = into.get(key, 0) + int(bucket[key])
        kinds[ALL] = total
        return kinds


_stores: dict[str, HarnessStatsStore] = {}
_stores_lock = threading.Lock()


def store_for(services: SettingsView) -> HarnessStatsStore:
    """The engine's store (data_dir/harness_outcomes.json); in memory only without a data folder."""
    try:
        directory = Path(services.settings.paths.data_dir)
    except (AttributeError, TypeError):
        directory = None
    key = str(directory or "")
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = HarnessStatsStore(directory / STATS_FILE if directory else None)
        return store


def forget_stores() -> None:
    """Tests: the next store_for() reads the file again."""
    with _stores_lock:
        _stores.clear()


# --------------------------------------------------------------------------- #
# Choice
# --------------------------------------------------------------------------- #

@dataclass
class Score:
    profile: str
    turns: int
    ok: int
    rate: float | None
    median_s: float | None
    times: list[float] = field(default_factory=list)
    unverified: int = 0

    def line(self) -> str:
        apart = f", {self.unverified} unverified" if self.unverified else ""
        if not self.turns:
            return f"{self.profile}: no turns measured{apart}"
        rate = f"{round(100 * self.ok / self.turns)}%"
        timing = f", median {round(self.median_s)} s to a verified change" if self.median_s is not None else ""
        return f"{self.profile}: {self.ok}/{self.turns} passed ({rate}){timing}{apart}"


@dataclass
class Choice:
    profile: str
    text: str
    reasons: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)


def score_of(profile: str, bucket: dict | None) -> Score:
    bucket = bucket or {}
    ok, failed = int(bucket.get("ok") or 0), int(bucket.get("failed") or 0)
    turns = ok + failed
    times = [float(value) for value in bucket.get("times") or []]
    unverified = int(bucket.get("unverified") or 0) + int(bucket.get("rejected") or 0)
    return Score(profile, turns, ok, ok / turns if turns else None, statistics.median(times) if times else None, times,
                 unverified)


def fisher_one_sided(ok: int, turns: int, other_ok: int, other_turns: int) -> float:
    """
    One-sided Fisher exact test: the probability, with the same pass rate for both, that the first profile passes
    at least `ok` of its `turns` given the passes of both (hypergeometric tail). 1.0 without turns on either side.
    """
    if not turns or not other_turns:
        return 1.0
    passes, total = ok + other_ok, turns + other_turns
    tail = sum(math.comb(turns, k) * math.comb(other_turns, passes - k)
               for k in range(ok, min(turns, passes) + 1) if passes - k <= other_turns)
    return min(1.0, tail / math.comb(total, passes))


def rate_tests(lean: Score, full: Score) -> tuple[float, float]:
    """(p of lean's lead, p of full's lead): see fisher_one_sided."""
    return (fisher_one_sided(lean.ok, lean.turns, full.ok, full.turns),
            fisher_one_sided(full.ok, full.turns, lean.ok, lean.turns))


def median_error(times: list[float]) -> float:
    """Standard error of the median from the measured spread (robust: the median absolute deviation)."""
    middle = statistics.median(times)
    sigma = 1.4826 * statistics.median([abs(value - middle) for value in times])
    return 1.2533 * sigma / math.sqrt(len(times))


def time_margin(lean: Score, full: Score) -> float | None:
    """NOISE_Z standard errors of the difference of the two median times; None without MIN_TIMES times each."""
    if len(lean.times) < MIN_TIMES or len(full.times) < MIN_TIMES:
        return None
    return NOISE_Z * math.hypot(median_error(lean.times), median_error(full.times))


def better(lean: Score, full: Score) -> tuple[bool, str]:
    """(lean wins, why): see the module docstring. A difference inside the noise margin keeps full."""
    if lean.rate is None or full.rate is None:
        return False, "no measurement"
    p_lean, p_full = rate_tests(lean, full)
    if p_lean < RATE_ALPHA:
        return True, f"higher pass rate, Fisher p = {p_lean:.3f} < {RATE_ALPHA}"
    if p_full < RATE_ALPHA:
        return False, f"higher pass rate of full, Fisher p = {p_full:.3f} < {RATE_ALPHA}"
    seconds = time_margin(lean, full)
    if seconds is not None and lean.rate >= full.rate and full.median_s - lean.median_s > seconds:
        return True, (f"same pass rate within the noise (Fisher p = {p_lean:.2f}), faster to a verified change by "
                      f"more than {round(seconds)} s")
    return False, f"same score within the noise (Fisher p = {min(p_lean, p_full):.2f}): no evidence yet, full kept"


def brief(score: Score) -> dict:
    """The evidence of one profile (without its list of times)."""
    return {key: value for key, value in score.__dict__.items() if key != "times"}


def decide(buckets: dict[str, dict[str, dict]], kind: str, needed: int) -> Choice:
    """The choice from the measured buckets (kind -> profile -> counts): see the module docstring. Pure."""
    for scope in ([kind] if kind else []) + [ALL]:
        per_profile = buckets.get(scope) or {}
        full, lean = score_of(FULL, per_profile.get(FULL)), score_of(LEAN, per_profile.get(LEAN))
        if full.turns >= needed and lean.turns >= needed:
            lean_wins, why = better(lean, full)
            profile = LEAN if lean_wins else FULL
            where = f"{kind} tasks" if scope == kind else "all coding tasks"
            text = f"harness auto: {profile} ({why}, {where})"
            return Choice(profile, text, [full.line(), lean.line()],
                          {"scope": scope, "full": brief(full), "lean": brief(lean), "min_samples": needed,
                           "noise_z": NOISE_Z, "rate_alpha": RATE_ALPHA,
                           "p_lean_better": round(rate_tests(lean, full)[0], 4),
                           "p_full_better": round(rate_tests(lean, full)[1], 4),
                           "time_margin_s": None if (seconds := time_margin(lean, full)) is None else round(seconds, 1)})
    per_profile = buckets.get(kind) or {}
    full, lean = score_of(FULL, per_profile.get(FULL)), score_of(LEAN, per_profile.get(LEAN))
    text = f"harness auto: full (not enough samples: {needed} turns of each profile needed)"
    return Choice(FULL, text, [full.line(), lean.line()],
                  {"scope": "", "full": brief(full), "lean": brief(lean), "min_samples": needed})


async def choose(services: ModelAccess, model: Any, kind: str) -> Choice:
    """The profile of an auto turn for this model and kind of coding task. Never raises (full on any error)."""
    try:
        from engine.agents.strategy.strategy_budget import current_machine

        machine = await current_machine(services)
        buckets = store_for(services).buckets(str(getattr(model, "name", "") or ""), machine)
        return decide(buckets, kind, min_samples())
    except Exception as exc:
        logger.debug("Harness choice not computed: %s", exc)
        return Choice(FULL, "harness auto: full (no measurement available)")


# --------------------------------------------------------------------------- #
# End of a turn
# --------------------------------------------------------------------------- #

def mark_turn(recorder: Any, profile: str, kind: str, auto: bool = False) -> None:
    """The run part read at the end of the turn (profile, kind, start). Never raises."""
    try:
        recorder.set_part(PART, {"profile": profile, "kind": kind, "auto": bool(auto), "started": time.time()})
    except Exception as exc:
        logger.debug("Harness part not set: %s", exc)
    from engine.agents.runs import turn_resources      # BENCH-HONEST: the turn's peaks, sampled off the event loop

    turn_resources.begin_run(getattr(recorder, "run_id", None))


async def record_turn(services: ModelAccess, recorder: Any, loop: Any, status: str, task_store: Any = None) -> dict | None:
    """
    Counts the finished coding turn for its model, kind and profile, and keeps what was counted in the run (with a
    task store) so that a later regenerate / undo can amend it. Measurement only. Never raises.
    """
    try:
        part = recorder.part(PART) if recorder is not None and hasattr(recorder, "part") else None
        if not part or loop is None or not getattr(loop._config, "coding", False):
            return None
        from engine.agents.strategy.strategy_budget import current_machine
        from engine.llm.catalogue.model_tasks import SUCCESS, UNVERIFIED, turn_result

        result = turn_result(status, loop)
        if result is None:
            return None
        success = result == SUCCESS
        verified = success and getattr(loop, "last_test_ok", None) is True
        seconds = max(0.0, time.time() - float(part.get("started") or time.time())) if verified else None
        model = chosen_model(loop)
        if not model:                    # the model it was chosen for is not known: nothing counted (review 2026-10-29)
            return None
        machine = await current_machine(services)
        kind, profile = part.get("kind") or "", part.get("profile") or FULL
        store_for(services).record(model, machine, kind, profile, None if result == UNVERIFIED else success, seconds)
        run_id = getattr(recorder, "run_id", None)
        if task_store is not None and run_id and kind and profile in PROFILES:
            task_store.write(run_id, parts={OUTCOME_PART: {"model": model, "machine": machine, "kind": kind,
                                                           "profile": profile, "success": success,
                                                           "outcome": result, "seconds": seconds, "amended": ""}})
        return {**part, "success": success, "outcome": result, "seconds": seconds, "machine": machine}
    except Exception as exc:
        logger.debug("Harness outcome not recorded: %s", exc)
        return None


def chosen_model(loop: Any) -> str:
    """
    The model the turn's profile was chosen for: after an escalation loop._config.model is the bigger model the turn
    ended on, and its outcome was credited to it (review 2026-10-29). The escalation state keeps the first one.
    The same after architect -> editor: loop._config.model is the editor, the profile was chosen for the turn's model
    (kept by the escalation state, made at the turn's start); without that state "" (the turn is not counted: never
    credited to the editor, nor to an architect that may be agent.planner_model) (review 2026-10-29).
    """
    current = loop._config.model.name
    escalation = getattr(getattr(loop, "assist", None), "escalation", None)
    plan = getattr(loop, "architect_plan", None)
    handed = plan is not None and getattr(getattr(plan, "editor", None), "name", None) == current
    if escalation is not None and (getattr(escalation, "escalated", False) or handed):
        first = str(getattr(getattr(escalation, "profile", None), "name", "") or "")
        if first:
            return first
    return "" if handed else current


def amend_run(services: SettingsView, task_store: Any, run_id: str, reason: str) -> bool:
    """A counted pass of this run becomes a failure, an unverified one rejected (once): regenerated or reverted.
    True when changed. Never raises."""
    try:
        counted = (task_store.state(run_id) or {}).get(OUTCOME_PART) or {}
        unverified = counted.get("outcome") == "unverified"
        if not (counted.get("success") or unverified) or counted.get("amended"):
            return False
        store_for(services).amend(counted["model"], counted["machine"], counted["kind"], counted["profile"],
                                  counted.get("seconds"), unverified=unverified)
        task_store.write(run_id, parts={OUTCOME_PART: {**counted, "amended": reason}})
        return True
    except Exception as exc:
        logger.debug("Harness outcome not amended: %s", exc)
        return False
