"""
The shared names of the verification session (engine/coding/verification/session.py): levels and budget shares,
the default executor, the turn's time Budget and the VerificationReport a phase returns.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.coding.verification import findings as F
from engine.coding.verification.evidence import RunRecord

logger = logging.getLogger("engine.coding.verification.session")     # one log name for the session and its mixins

Executor = Callable[[list[str], Path, float, dict[str, str]], Awaitable[tuple[int, str]]]
StatusCallback = Callable[[str], Awaitable[None]]

OFF, LIGHT, STANDARD, THOROUGH = "off", "light", "standard", "thorough"
LEVELS = (OFF, LIGHT, STANDARD, THOROUGH)
DEFAULT_MAX_S = {OFF: 0.0, LIGHT: 120.0, STANDARD: 300.0, THOROUGH: 900.0}
BASELINE_SHARE = 0.3            # at most this share of the turn budget goes to the baseline
IMPACT_SHARE = 0.3              # ... and this share to the intermediate impact runs (the rest is kept for the end)
SMALL_SUITE_FILES = 60          # unknown duration: suites up to this many test files are tried whole for the baseline
MIN_RUN_S = 3.0                 # no run is started with less budget than this
MAX_FLAKY_RERUNS = 5
MAX_FIX_ROUNDS = 2
TEST_DIR_NAMES = {"tests", "test", "__tests__", "testdata", "fixtures", "spec"}
NEW_TESTS_MUTANTS, NEW_TESTS_MUTATION_S = 6, 60.0       # standard: cheap mutation sample when the turn added tests


async def default_executor(command: list[str], cwd: Path, timeout_s: float, env: dict[str, str]) -> tuple[int, str]:
    """Runs the command without a sandbox (the agent integration passes a sandboxed executor)."""
    from engine.tools.code.execution import run_process
    return await run_process(command, cwd, timeout_s, extra_env=env)


class Budget:
    """
    Time budget of the turn: the baseline and the intermediate runs cannot eat the time of the final check. With a time
    budget from the turn's caller (follow_turn; engine/agents/strategy/turn_deadline.py) no phase gets more than what is
    left of the turn but its closing step; `clamped` says the last allowance was the turn's, not the phase's own.
    """

    def __init__(self, total_s: float):
        self.total = max(0.0, float(total_s))
        self.turn: Any = None                        # the caller's deadline (a TurnBudget); None = none
        self.clamped = False
        self.spent: dict[str, float] = {"baseline": 0.0, "impact": 0.0, "final": 0.0}

    @property
    def used(self) -> float:
        return sum(self.spent.values())

    @property
    def remaining(self) -> float:
        return max(0.0, self.total - self.used)

    def allowance(self, phase: str) -> float:
        caps = {"baseline": BASELINE_SHARE * self.total, "impact": IMPACT_SHARE * self.total, "final": self.total}
        own = max(0.0, min(self.remaining, caps.get(phase, self.total) - (self.spent.get(phase, 0.0) if phase != "final" else 0.0)))
        if self.turn is None:
            return own
        from engine.agents.strategy import turn_deadline
        limit = turn_deadline.of_budget(self.turn, own, final=phase == "final")
        self.clamped = limit.clamped
        return limit.seconds

    def follow_turn(self, turn: Any) -> None:
        self.turn = turn

    def cut_note(self, timeout_s: float) -> str:
        """Why a run that did not finish was stopped."""
        if self.clamped:
            from engine.agents.strategy.turn_deadline import NOT_FINISHED
            return f"{NOT_FINISHED}, stopped after {timeout_s:.0f} s"
        return f"timed out after {timeout_s:.0f} s"

    def charge(self, phase: str, seconds: float) -> None:
        self.spent[phase] = self.spent.get(phase, 0.0) + max(0.0, seconds)


@dataclass
class VerificationReport:
    phase: str                                       # baseline | impact | final
    findings: list[F.Finding] = field(default_factory=list)
    records: list[RunRecord] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    proofs: list[dict[str, Any]] = field(default_factory=list)    # red/green results (effective tests too)

    @property
    def blocking(self) -> list[F.Finding]:
        return [f for f in self.findings if f.blocking]

    @property
    def ok(self) -> bool:
        return not self.blocking

    def of_kind(self, kind: str) -> list[F.Finding]:
        return [f for f in self.findings if f.kind == kind]

    def to_dict(self) -> dict[str, Any]:
        return {"phase": self.phase, "ok": self.ok, "findings": [f.to_dict() for f in self.findings],
                "runs": [r.to_dict() for r in self.records], "skipped": list(self.skipped),
                "duration_s": round(self.duration_s, 2), "proofs": list(self.proofs)}

    def summary_line(self) -> str:
        tests = sum(r.total for r in self.records if not r.in_copy)
        parts = [f"{len(self.records)} run(s), {tests} test result(s)"]
        for kind in F.KINDS:
            found = self.of_kind(kind)
            if found:
                parts.append(f"{kind}: {sum(max(1, len(f.test_ids) or sum(len(v) for v in f.lines.values())) for f in found)}")
        return "; ".join(parts)

    def note_for_model(self, fix: bool = False) -> str:
        """Plain English note for the model ("" when there is nothing worth saying)."""
        if not self.findings and not self.records:
            return ""
        if self.phase == "impact":
            title = "[Automatic tests after your edits]"
        else:
            title = "[Automatic verification before finishing]"
        blocking = self.blocking
        own_tests = [f for f in self.findings if not f.blocking and f.kind in F.NEW_TEST_KINDS]
        others = [f for f in self.findings if not f.blocking and f.kind not in F.NEW_TEST_KINDS]
        ran = " They ran on the current files: run_tests on them would return the same." if self.phase == "impact" else ""
        lines = [f"{title} {self.summary_line()}.{ran}"]
        if blocking:
            lines.append("Problems to fix:" if fix else "Problems found:")
            lines += [f.for_model() for f in blocking]
        if own_tests:                                    # the turn's own tests, red as expected at this stage
            lines.append("Your new tests (not blocking at this stage):")
            lines += [f.for_model() for f in own_tests]
        if others:
            lines.append("Not blocking (do not try to fix pre-existing or flaky tests unless asked):")
            lines += [f.for_model() for f in others]
        if not self.findings:
            lines.append("All the tests that were run pass.")
        if fix and blocking:
            lines.append("Fix the code (or the new tests, if they are wrong), then finish. Do not claim the tests pass "
                         "unless they do.")
        if self.phase == "impact" and self.records:          # v2: 28 reruns of what this note had just reported
            lines.append("These tests ran on the current files: run_tests on them would return this.")
        return "\n".join(lines)

def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
