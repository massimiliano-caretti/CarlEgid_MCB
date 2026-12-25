"""
Evidence log of a turn: every test / build / lint run, with what it proved.

It is the single source of truth for claims such as "the tests pass": a claim is backed only when
a run recorded here, made AFTER the last edit (`edit_generation` equal to the current one), says so.
A run that executed no test at all (pytest exit code 5 "no tests collected", only skips, 0 tests counted) is no
evidence: it does not count as a run after the last edit (tests_status "not_run", with the reason).
A run killed by the time budget (timed_out) is reported "not run", never "failed": its partial results prove nothing
either way, so it is left out of the statuses (tests, build, lint, full suite) with its own reason.
Runs come from the automatic verification (baseline, impact, final, red/green, flaky re-runs), from the
run_tests tool and from run_shell commands that look like tests, builds or linters.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from engine.core.i18n import mark, msg
from engine.coding.verification.run_counts import no_test_evidence

PASSED, FAILED, ERROR, SKIPPED = "passed", "failed", "error", "skipped"
MAX_RECORDS = 200
# Reason shown when the only test runs after the last change executed no test (msg() template)
NO_TESTS_REASON = mark("Not verified: the test run after the last change executed no tests (none collected or all skipped).")
# Reason shown when the only test runs after the last change were killed by the time budget (msg() template)
TIMED_OUT_REASON = mark("Not verified: the test run after the last change did not finish in time (stopped by the time budget).")




@dataclass
class RunRecord:
    kind: str                                   # test | build | lint
    source: str                                 # baseline | impact | final | full | redgreen | flaky_rerun (alone) |
                                                # group_rerun (the same run again) | other_suite (other_suites.py) | run_tests | shell
    command: str
    framework: str = ""
    selection: list[str] = field(default_factory=list)       # test files / ids / packages ([] with full_suite = everything)
    full_suite: bool = False
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    errored: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)     # when ids are not available (generic commands)
    duration_s: float = 0.0
    exit_code: int | None = None
    timed_out: bool = False
    timestamp: str = ""
    changed_files: list[str] = field(default_factory=list)   # files changed in the turn at that moment
    edit_generation: int = 0                                 # number of edits of the turn when the run started
    in_copy: bool = False                                    # run in an isolated copy (red/green), not the project
    cached: bool = False                                     # result reused from the baseline cache
    note: str = ""
    recorded_at: float = 0.0                                 # epoch seconds when recorded (end of the run)

    def __post_init__(self) -> None:
        self.timestamp = self.timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")

    @property
    def ok(self) -> bool:
        """No failure (a run without tests is not a failure, but it proves nothing: see no_tests)."""
        if self.timed_out:
            return False
        if self.failed or self.errored:
            return False
        return self.exit_code in (0, None) or (self.exit_code == 5 and self.framework == "pytest")

    @property
    def executed(self) -> int:
        """Tests that really ran (passed, failed or errored; skipped ones excluded)."""
        ids = len(self.passed) + len(self.failed) + len(self.errored)
        if ids:
            return ids
        counts = self.counts or {}
        return sum(int(counts.get(key) or 0) for key in ("passed", "failed", "errors"))

    @property
    def no_tests(self) -> bool:
        """A test run that executed no test: pytest exit code 5, only skips, or explicit zero counts.
        Runs whose number of tests is unknown (generic shell commands) are not "empty"."""
        if self.kind != "test" or self.timed_out or self.failed or self.errored:
            return False
        return no_test_evidence(self.executed, self.exit_code, self.framework, counted=bool(self.counts),
                                skipped=bool(self.skipped))           # the shared rule (run_counts.py)

    @property
    def total(self) -> int:
        ids = len(self.passed) + len(self.failed) + len(self.errored) + len(self.skipped)
        return ids or sum(self.counts.values())

    def failing(self) -> list[str]:
        return [*self.failed, *self.errored]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ok"] = self.ok
        return data


class EvidenceLog:
    """Runs of one turn, in order. `generation` is kept up to date by the session (edits so far)."""

    def __init__(self) -> None:
        self.records: list[RunRecord] = []
        self.test_selection: dict[str, str] = {}      # test / package -> why it was selected (impact.py, "why these tests")
        self.generation = 0
        self.baseline_failures: set[str] = set()        # failing before the turn (set by the session)
        self.skipped: list[str] = []                    # what was not verified, with the reason
        self.started = time.time()

    def record(self, record: RunRecord) -> RunRecord:
        record.recorded_at = record.recorded_at or time.time()
        self.records.append(record)
        del self.records[:-MAX_RECORDS]
        return record

    def note_skipped(self, reason: str) -> None:
        if reason not in self.skipped:
            self.skipped.append(reason)

    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #

    def runs(self, kind: str | None = "test", in_copy: bool = False) -> list[RunRecord]:
        return [r for r in self.records if (kind is None or r.kind == kind) and r.in_copy == in_copy]

    def last_run(self, kind: str = "test") -> RunRecord | None:
        runs = [r for r in self.runs(kind) if not r.cached]
        return runs[-1] if runs else None

    def last_full_run(self) -> RunRecord | None:
        """Last full-suite test run in the real project (cached baselines and runs without tests excluded)."""
        runs = [r for r in self.runs("test") if r.full_suite and not r.cached and not r.no_tests and not r.timed_out]
        return runs[-1] if runs else None

    def fresh_runs(self, kind: str = "test") -> list[RunRecord]:
        """Runs made after the last edit of the turn (they describe the code as it is now); a test run that
        executed no test is not evidence and is left out (empty_fresh_runs), as is a run killed by the time budget
        (timed_out_fresh_runs: "not run", not "failed")."""
        return [r for r in self.runs(kind) if r.edit_generation == self.generation and not r.cached
                and r.source != "baseline" and not r.no_tests and not r.timed_out]

    def timed_out_fresh_runs(self, kind: str = "test") -> list[RunRecord]:
        """Runs after the last edit killed by the time budget (reported "not run")."""
        return [r for r in self.runs(kind) if r.edit_generation == self.generation and not r.cached
                and r.source != "baseline" and r.timed_out]

    def empty_fresh_runs(self) -> list[RunRecord]:
        """Test runs after the last edit that executed no test (e.g. pytest "no tests collected")."""
        return [r for r in self.runs("test") if r.edit_generation == self.generation and not r.cached
                and r.source != "baseline" and r.no_tests]

    def edit_lint_warnings(self) -> int:
        """Distinct problems of the project's own lint rules reported on the lines written in the turn, right after the
        edits (engine/coding/analysis/edit_lint.py records one lint run per edit, counting only the problems not seen before)."""
        return sum(int((r.counts or {}).get("new_warnings_on_changed_lines") or 0)
                   for r in self.runs("lint") if r.source == "edit")

    def latest_status(self) -> dict[str, str]:
        """Latest known outcome of every test id in the real project after the last edit. A test re-run alone says
        nothing about the suite: its pass never replaces the failure among the others (session_runs._flaky)."""
        status: dict[str, str] = {}
        for record in self.fresh_runs():
            if record.source == "flaky_rerun":
                continue
            for name, ids in ((PASSED, record.passed), (FAILED, record.failed), (ERROR, record.errored),
                              (SKIPPED, record.skipped)):
                for test_id in ids:
                    status[test_id] = name
        return status

    def summary(self) -> dict[str, Any]:
        """
        What the evidence supports, for claim checking and the interface:
          tests_status   passed | failed | only_pre_existing_failures | not_run   (after the last edit)
          full_suite     the last fresh run covered the whole suite
        """
        fresh = self.fresh_runs()
        status = self.latest_status()
        failing = sorted(i for i, s in status.items() if s in (FAILED, ERROR))
        generic_failed = any(not r.ok and not r.failing() for r in fresh)       # commands without per-test ids
        new_failures = [i for i in failing if i not in self.baseline_failures]
        not_run_reason = ""
        if not fresh:
            tests_status = "not_run"
            if self.timed_out_fresh_runs():
                not_run_reason = msg(TIMED_OUT_REASON)
            elif self.empty_fresh_runs():
                not_run_reason = msg(NO_TESTS_REASON)
        elif new_failures or generic_failed:
            tests_status = "failed"
        elif failing:
            tests_status = "only_pre_existing_failures"
        else:
            tests_status = "passed"
        full = self.last_full_run()
        builds = self.fresh_runs("build")
        lints = self.fresh_runs("lint")
        return {
            "tests_status": tests_status,
            "not_run_reason": not_run_reason,
            "tests_ran_after_last_edit": bool(fresh),
            "full_suite_after_last_edit": any(r.full_suite for r in fresh),
            "passing": sum(1 for s in status.values() if s == PASSED),
            "failing": failing,
            "new_failures": new_failures,
            "pre_existing_failures": sorted(i for i in failing if i in self.baseline_failures),
            "last_full_run": full.to_dict() if full else None,
            "build_status": _status_of(builds),
            "lint_status": _status_of(lints),
            "new_warnings_on_changed_lines": self.edit_lint_warnings(),
            "runs": len(self.records),
            "skipped": list(self.skipped),
            "edit_generation": self.generation,
        }

    def summary_text(self) -> str:
        """Short English description (for prompts and logs)."""
        data = self.summary()
        text = {"passed": f"tests passed after the last edit ({data['passing']} tests)",
                "failed": f"tests FAIL after the last edit: {', '.join(data['new_failures'][:5]) or 'see output'}",
                "only_pre_existing_failures": f"only pre-existing failures remain: {', '.join(data['failing'][:5])}",
                "not_run": "no test run after the last edit"}[data["tests_status"]]
        if data["not_run_reason"]:
            text += (" (the run did not finish in time)" if self.timed_out_fresh_runs()
                     else " (the run executed no tests)")
        if data["full_suite_after_last_edit"]:
            text += " (full suite)"
        if data["skipped"]:
            text += "; not verified: " + "; ".join(data["skipped"][:3])
        return text

    def to_dict(self) -> dict[str, Any]:
        return {"records": [r.to_dict() for r in self.records], "summary": self.summary()}


def _status_of(records: list[RunRecord]) -> str:
    if not records:
        return "not_run"
    return "passed" if records[-1].ok else "failed"
