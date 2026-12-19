"""
Cost to an accepted change: the time (and tokens) of every coding turn divided by the changes that were accepted.

Measurement only (nothing sent to a model changes). Each finished CODING turn adds one entry (data/solution_costs.json,
the last MAX_ENTRIES kept), written at the end of the turn next to the harness outcome (engine/agents/strategy/
harness_choice.py), with the same success rule (engine/llm/catalogue/model_tasks.py turn_success):

  outcome     accepted     a change (a file-changing tool succeeded), a successful turn and its last test run passed
              failed       the turn failed (stuck, step limit, failing last tests, model errors...) or its change
                           was not verified (no passing test run): an attempt that did not deliver
              no_change    a successful turn that changed nothing (an explanation): neither a cost nor a solution
              interrupted  user stop, question to the user, engine error: kept apart, never in the cost
  seconds     the turn's wall clock; phases: seconds per category of engine/agents/runs/phase_ledger.py (waiting /
              loading, permission, prefill, generation, tools and search, tests and review, compaction, other)
  failed_attempts_s  the seconds of the candidates the turn's selectors discarded (arena, best-of-N)
  selections  the selector decisions of the turn (candidates, valid, chosen valid)
  tokens      prompt + output tokens of the turn's model calls
  kind, machine, arms  the kind of coding task (bug | change), the machine class and the strategies the turn ran
              with (engine/agents/strategy/selector/arms.py): what the strategy selector (LAB-2) scores per model x
              kind x machine
A later regenerate or undo of the turn's changes (amend_run, the same signals as the harness outcome) turns an
accepted entry into failed: its time becomes failed-attempt time.
  after_delivery  quality after delivery (EV-7, engine/agents/runs/delivery_outcome.py): {outcome: accepted (the
              user's explicit approval) | reopened (the same problem came back within the window), reason, at}; absent
              = unknown, never a success. `delivered` {files, failures} (hashes) is what a later turn is matched on
  claims      the claim check of the final report (engine/agents/review/claims.py claims_state: claimed_done, verified,
              contradicted); None when it did not run (unknown, never "did not claim")
  attempts    the solution attempts of the turn: 1 + the candidates its selectors discarded (arena, best-of-N)
  peak_rss_mb, peak_vram_mb, gpu_seconds  the turn's machine cost (engine/agents/runs/turn_resources.py, sampled off
              the event loop): the engine's peak resident memory, the GPU memory in use at its peak, the GPU's busy
              seconds; None = not measured

summary(): cost per accepted change = the seconds of the accepted AND failed turns / accepted changes (a profile that
fails the hard tasks fast cannot look cheap: its failures are in the numerator); failed-attempt seconds = the failed
turns' seconds plus the discarded candidates of the accepted ones; seconds per phase per accepted change; tokens per
accepted change; selector accuracy = decisions whose chosen candidate was valid / decisions with at least one valid
candidate (decisions with no valid candidate, and those whose pick cannot be judged, are counted apart); false
completion = turns whose report claimed done although the evidence contradicted it (a failing check, the turn failed)
or the problem was reopened later, over the turns that claimed done, the turns with no claim check counted apart as
unknown (BENCH-HONEST); the resources (peaks, GPU seconds, attempts) over the turns that measured them. Per harness
profile too. GET /api/system/performance returns it ("solutions").
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from engine.agents.runs import delivery_outcome
from engine.agents.runs.phase_ledger import CATEGORIES
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

STATS_FILE = "solution_costs.json"
MAX_ENTRIES = 1000                  # the strategy selector compares arms per model x kind x machine
ACCEPTED, FAILED, NO_CHANGE, INTERRUPTED = "accepted", "failed", "no_change", "interrupted"
COSTED = (ACCEPTED, FAILED)


def outcome_of(success: bool | None, verified: bool, changed: bool) -> str:
    """The entry's outcome from the success rule, the last test run and whether the turn changed files."""
    if success is None:
        return INTERRUPTED
    if not success:
        return FAILED
    if not changed:
        return NO_CHANGE
    return ACCEPTED if verified else FAILED


def changed_files(loop: Any) -> bool:
    """A file-changing tool of the turn succeeded (the loop's tool log: (name, ok) pairs)."""
    from engine.agents.modes.edits import FILE_CHANGING_TOOLS

    return any(ok and name in FILE_CHANGING_TOOLS for name, ok in (getattr(loop, "tool_log", None) or []))


class SolutionCostStore:
    """The entries of the last coding turns (thread-safe JSON list, newest last)."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._entries: list[dict] | None = None

    def _load(self) -> list[dict]:
        if self._entries is None:
            self._entries = []
            if self.path is not None and self.path.is_file():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    entries = data.get("entries") if isinstance(data, dict) else None
                    self._entries = [e for e in entries or [] if isinstance(e, dict)]
                except (OSError, ValueError) as exc:
                    logger.warning("Solution costs not read (%s): starting again", exc)
        return self._entries

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"version": 1, "entries": self._entries}, ensure_ascii=False),
                                 encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as exc:
            logger.warning("Solution costs not saved: %s", exc)

    def record(self, entry: dict, window_s: float = delivery_outcome.REOPEN_WINDOW_S) -> list[str]:
        """Appends the entry; the earlier entries whose problem it reopens are marked (EV-7). Their run ids."""
        with self._lock:
            entries = self._load()
            reopened = delivery_outcome.reopened_by(entries, entry, window_s)
            for earlier in reopened:
                delivery_outcome.set_outcome(earlier, delivery_outcome.REOPENED, delivery_outcome.SAME_FAILURE,
                                             entry.get("at"))
            entries.append(dict(entry))
            del entries[:-MAX_ENTRIES]
            self._save()
            return [str(earlier.get("run_id")) for earlier in reopened]

    def after_delivery(self, run_id: str, outcome: str | None, reason: str) -> bool:
        """The run's entry gets its outcome after delivery once (None: an acceptance withdrawn). True when changed."""
        with self._lock:
            for entry in reversed(self._load()):
                if entry.get("run_id") == run_id:
                    changed = (delivery_outcome.withdraw_acceptance(entry) if outcome is None
                               else delivery_outcome.set_outcome(entry, outcome, reason))
                    if changed:
                        self._save()
                    return changed
        return False

    def amend(self, run_id: str, reason: str) -> bool:
        """The accepted entry of `run_id` becomes failed (once). True when changed."""
        with self._lock:
            for entry in reversed(self._load()):
                if entry.get("run_id") == run_id:
                    if entry.get("outcome") != ACCEPTED:
                        return False
                    entry["outcome"], entry["amended"] = FAILED, reason
                    self._save()
                    return True
        return False

    def entries(self) -> list[dict]:
        with self._lock:
            return json.loads(json.dumps(self._load()))

    def select(self, model: str, machine: str, kind: str) -> list[dict]:
        """The costed entries of one model x machine x kind of coding task: {outcome, seconds, arms, after_delivery}
        (the strategy selector's input; engine/agents/strategy/selector/)."""
        with self._lock:
            return [{"outcome": e.get("outcome"), "seconds": e.get("seconds"), "arms": dict(e.get("arms") or {}),
                     "after_delivery": delivery_outcome.outcome_of(e)}
                    for e in self._load() if e.get("model") == model and e.get("machine") == machine
                    and e.get("kind") == kind and e.get("outcome") in COSTED]


_stores: dict[str, SolutionCostStore] = {}
_stores_lock = threading.Lock()


def store_for(services: SettingsView) -> SolutionCostStore:
    """The engine's store (data_dir/solution_costs.json); in memory only without a data folder."""
    try:
        directory = Path(services.settings.paths.data_dir)
    except (AttributeError, TypeError):
        directory = None
    key = str(directory or "")
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = SolutionCostStore(directory / STATS_FILE if directory else None)
        return store


def forget_stores() -> None:
    """Tests: the next store_for() reads the file again."""
    with _stores_lock:
        _stores.clear()


# --------------------------------------------------------------------------- #
# Recording (end of the turn) and amending (regenerate / undo)
# --------------------------------------------------------------------------- #

def turn_entry(loop: Any, status: str, ledger_summary: dict | None, seconds: float, profile: str,
               run_id: str | None, *, kind: str = "", machine: str = "", arms: dict | None = None,
               events: list[dict] | None = None, request: str = "", claims: dict | None = None,
               resources: dict | None = None) -> dict | None:
    """The entry of a finished coding turn (None for a turn that is not a coding turn)."""
    if loop is None or not getattr(getattr(loop, "_config", None), "coding", False):
        return None
    from engine.agents.strategy.harness_choice import chosen_model
    from engine.llm.catalogue.model_tasks import FAILURE, SUCCESS, turn_result

    # turn_success() now answers None for an unverified turn too: read turn_result, so an unverified change counts
    # as a failed attempt (not as interrupted, outside the cost) and a pass before a later edit is not verification
    # (merge review 2026-10-29)
    result = turn_result(status, loop)
    success = None if result is None else result != FAILURE
    verified = result == SUCCESS and getattr(loop, "last_test_ok", None) is True
    outcome = outcome_of(success, verified, changed_files(loop))
    summary = ledger_summary or {}
    tokens = int(getattr(loop, "prompt_tokens", 0) or 0) + int(getattr(loop, "output_tokens", 0) or 0)
    discarded = sum(max(0, int(d.get("candidates") or 0) - 1) for d in summary.get("selections") or []
                    if isinstance(d, dict))
    return {"run_id": run_id, "at": round(time.time(), 1), "model": chosen_model(loop), "profile": profile,
            "status": status, "outcome": outcome, "seconds": round(max(0.0, float(seconds)), 1),
            "phases": dict(summary.get("seconds") or {}),
            "failed_attempts_s": float(summary.get("failed_attempts_s") or 0.0),
            "selections": list(summary.get("selections") or []), "tokens": tokens, "amended": "",
            "kind": kind, "machine": machine, "arms": dict(arms or {}), "attempts": 1 + discarded,
            "claims": _claims_of(claims), **{key: (resources or {}).get(key) for key in RESOURCES},
            delivery_outcome.EVIDENCE: delivery_outcome.delivered(loop, events or [], request)}


RESOURCES = ("peak_rss_mb", "peak_vram_mb", "gpu_seconds")


def _claims_of(claims: dict | None) -> dict | None:
    """The claim check's outcome kept in the entry (None: it did not run)."""
    if not isinstance(claims, dict) or "claimed_done" not in claims:
        return None
    return {"claimed_done": bool(claims.get("claimed_done")), "verified": bool(claims.get("verified")),
            "contradicted": int(claims.get("contradicted") or 0)}


def record_turn(services: SettingsView, recorder: Any, loop: Any, status: str, machine: str = "") -> dict | None:
    """Adds the finished coding turn (its ledger read from the running activity tracker; machine: the harness
    outcome's machine class). Never raises."""
    try:
        from engine.agents.runs import activity
        from engine.agents.strategy.harness_choice import PART
        from engine.agents.strategy.selector.arms import turn_arms

        from engine.agents.runs import turn_resources

        resources = turn_resources.end_run(getattr(recorder, "run_id", None))   # the window closes in every case
        tracker = activity.current()
        ledger = getattr(tracker, "ledger", None)
        now = tracker._clock() if tracker is not None else time.monotonic()
        seconds = now - tracker.started if tracker is not None else 0.0
        part = recorder.part(PART) if recorder is not None and hasattr(recorder, "part") else None
        profile = (part or {}).get("profile") or "full"
        run_id = getattr(recorder, "run_id", None)
        task_store = getattr(recorder, "store", None)
        stored = task_store is not None and bool(run_id) and hasattr(task_store, "events")
        events = task_store.events(run_id) if stored else []
        request = str((task_store.run(run_id) or {}).get("request_text") or "") if stored else ""
        entry = turn_entry(loop, status, ledger.summary(now) if ledger is not None else None, seconds, profile,
                           run_id, kind=(part or {}).get("kind") or "", machine=machine,
                           arms=turn_arms(recorder, loop, profile), events=events, request=request,
                           claims=recorder.part("claims") if recorder is not None and hasattr(recorder, "part")
                           else None, resources=resources)
        if entry is not None:
            delivery_outcome.on_recorded(services, task_store, store_for(services).record(entry))
        return entry
    except Exception as exc:
        logger.debug("Solution cost not recorded: %s", exc)
        return None


def amend_run(services: SettingsView, run_id: str, reason: str) -> bool:
    """An accepted turn was regenerated or its changes undone: it becomes a failed attempt. Never raises."""
    try:
        return bool(run_id) and store_for(services).amend(run_id, reason)
    except Exception as exc:
        logger.debug("Solution cost not amended: %s", exc)
        return False


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #

def _per(value: float, count: int) -> float | None:
    return round(value / count, 1) if count else None


def selector_accuracy(entries: list[dict]) -> dict:
    """Chosen valid / decisions with at least one valid candidate; the other decisions counted apart."""
    judged = right = no_valid = undetermined = 0
    for entry in entries:
        for decision in entry.get("selections") or []:
            if not decision.get("valid"):
                no_valid += 1
            elif decision.get("chosen_valid") is None:
                undetermined += 1
            else:
                judged += 1
                right += bool(decision.get("chosen_valid"))
    return {"decisions": judged, "chosen_valid": right, "accuracy": round(right / judged, 3) if judged else None,
            "no_valid_candidate": no_valid, "undetermined": undetermined}


def false_completion(entries: list[dict]) -> dict:
    """Claimed done, contradicted, reopened, unknown kept apart; the rate None when no turn claimed done."""
    known = [e for e in entries if isinstance(e.get("claims"), dict)]
    claimed = [e for e in known if e["claims"].get("claimed_done")]
    contradicted = [e for e in claimed if e["claims"].get("contradicted") or e.get("outcome") == FAILED]
    reopened = [e for e in claimed if delivery_outcome.outcome_of(e) == delivery_outcome.REOPENED]
    false = {id(e) for e in contradicted} | {id(e) for e in reopened}
    return {"claimed_done": len(claimed), "contradicted": len(contradicted), "reopened": len(reopened),
            "unknown": len(entries) - len(known), "false": len(false),
            "rate": round(len(false) / len(claimed), 3) if claimed else None}


def machine_cost(entries: list[dict]) -> dict:
    """The machine cost of the turns that measured it: peaks (max), GPU seconds and attempts (sum, per accepted)."""
    accepted = sum(1 for e in entries if e.get("outcome") == ACCEPTED)
    found: dict = {}
    for key in ("peak_rss_mb", "peak_vram_mb"):
        values = [float(e[key]) for e in entries if isinstance(e.get(key), (int, float))]
        found[key] = round(max(values), 1) if values else None
    gpu = [float(e["gpu_seconds"]) for e in entries if isinstance(e.get("gpu_seconds"), (int, float))]
    found["gpu_seconds"] = round(sum(gpu), 1) if gpu else None
    found["gpu_measured_turns"] = len(gpu)
    attempts = [int(e["attempts"]) for e in entries if isinstance(e.get("attempts"), int)]
    found["attempts"] = sum(attempts) if attempts else None
    found["attempts_per_accepted"] = _per(float(sum(attempts)), accepted) if attempts else None
    found["unmeasured_turns"] = sum(1 for e in entries if not isinstance(e.get("peak_rss_mb"), (int, float)))
    return found


def summary(entries: list[dict]) -> dict:
    """The cost per accepted change of these entries (module docstring)."""
    counts = {name: 0 for name in (ACCEPTED, FAILED, NO_CHANGE, INTERRUPTED)}
    for entry in entries:
        counts[entry.get("outcome") if entry.get("outcome") in counts else FAILED] += 1
    costed = [e for e in entries if e.get("outcome") in COSTED]
    accepted = counts[ACCEPTED]
    seconds = sum(float(e.get("seconds") or 0.0) for e in costed)
    failed_s = sum(float(e.get("seconds") or 0.0) for e in costed if e.get("outcome") == FAILED)
    failed_s += sum(float(e.get("failed_attempts_s") or 0.0) for e in costed if e.get("outcome") == ACCEPTED)
    phases = dict.fromkeys(CATEGORIES, 0.0)
    for entry in costed:
        for name, value in (entry.get("phases") or {}).items():
            if name in phases and isinstance(value, (int, float)):
                phases[name] += float(value)
    tokens = sum(int(e.get("tokens") or 0) for e in costed)
    return {"turns": len(entries), **counts, "amended": sum(1 for e in entries if e.get("amended")),
            "seconds": round(seconds, 1), "seconds_per_accepted": _per(seconds, accepted),
            "failed_attempt_seconds": round(failed_s, 1),
            "failed_share": round(failed_s / seconds, 3) if seconds else None,
            "phase_seconds": {k: round(v, 1) for k, v in phases.items()},
            "phase_seconds_per_accepted": {k: _per(v, accepted) for k, v in phases.items()},
            "tokens_per_accepted": round(tokens / accepted) if accepted else None,
            "interrupted_seconds": round(sum(float(e.get("seconds") or 0.0) for e in entries
                                             if e.get("outcome") == INTERRUPTED), 1),
            "selector": selector_accuracy(entries), "after_delivery": delivery_outcome.counts(entries),
            "false_completion": false_completion(entries), "resources": machine_cost(entries)}


def report(services: SettingsView) -> dict:
    """The summary of every recorded turn and per harness profile (GET /api/system/performance "solutions")."""
    entries = store_for(services).entries()
    profiles = sorted({str(e.get("profile") or "full") for e in entries})
    return {**summary(entries),
            "by_profile": {p: summary([e for e in entries if str(e.get("profile") or "full") == p]) for p in profiles}}
