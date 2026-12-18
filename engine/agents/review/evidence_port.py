"""
Evidence of a coding turn, as the review layer sees it.

The review layer (independent reviewer, claim checker, verification card) only needs a small,
stable view of "what was actually verified in this turn":
  - the test runs, in order, and whether each one came after the last file change;
  - the successful executions of code after the last change (run_python, run_shell, ...);
  - when the verification package (engine/coding/verification) is available: baseline
    (pre-existing failures), regressions, impact / full-suite status, red->green proof of new
    tests, flaky tests, uncovered lines, its findings and what it skipped.

TurnEvidence is that view. collect_evidence() builds it from the agent loop (tool log and
outputs, plus the test runs made by the automatic verification) and merges what the
verification package recorded, when it is installed. Nothing here calls a model.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from engine.agents.modes.edits import FILE_CHANGING_TOOLS, PATH_EDIT_TOOLS
from engine.core.i18n import localization_fields, msg
from engine.coding.verification.evidence import NO_TESTS_REASON

logger = logging.getLogger(__name__)

EDITING_TOOLS = FILE_CHANGING_TOOLS                      # one shared definition (engine/agents/modes/edits.py)
# Tools whose success after the last change shows the code was actually run
EXECUTION_TOOLS = {"run_python", "run_shell", "shell_session", "python_session", "try_candidates"}
SUMMARY_LINE = re.compile(
    r"Tests \((?P<framework>[^)]*)\): (?P<status>ALL PASSED|THERE ARE FAILURES) - (?P<passed>\d+) passed, "
    r"(?P<failed>\d+) failed, (?P<errors>\d+) errors, (?P<skipped>\d+) skipped")
FAILURE_ENTRY = re.compile(r"^\[(\d+)\]\s*(.+)$", re.MULTILINE)
TARGET_LINE = re.compile(r"^Target: \S", re.MULTILINE)      # run_tests on a file / test: not the whole suite
COMMAND_LINE = re.compile(r"^Command: (?P<command>.+)$", re.MULTILINE)   # the exact command run_tests ran
MAX_FAILING_SHOWN = 8


@dataclass
class TestRun:
    """One run of the tests (by the agent, by the automatic verification or by the reviewer)."""
    __test__ = False                                     # not a pytest test class (name starts with "Test")
    ok: bool
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    failing: list[str] = field(default_factory=list)    # failing test ids (or the first line of each failure)
    after_last_edit: bool = False                        # no file was changed after this run
    source: str = "agent"                                # agent | verification | reviewer
    framework: str = ""
    full_suite: bool | None = None                       # the whole suite ran (None = unknown)

    @property
    def failures(self) -> int:
        return self.failed + self.errors

    @property
    def empty(self) -> bool:
        """Nothing ran (0 passed, 0 failed, 0 errors): such a run proves nothing."""
        return self.ok and self.passed + self.failed + self.errors == 0


@dataclass
class TurnEvidence:
    edits: int = 0                                       # successful file edits of the turn
    test_runs: list[TestRun] = field(default_factory=list)
    executions_after_edit: list[str] = field(default_factory=list)   # code run successfully after the last edit
    last_execution_failure: dict[str, str] = field(default_factory=dict)   # latest code run failed, even without tests
    tests_available: bool | None = None                  # False: run_tests found no tests in the project
    # Filled by the verification package when it is installed (engine/coding/verification)
    baseline_failures: list[str] = field(default_factory=list)       # failing BEFORE the turn (pre-existing)
    regressions: list[str] = field(default_factory=list)             # passing before, failing now
    impact_status: str = ""                              # passed | failed | not_run | "" (unknown)
    full_suite_status: str = ""
    test_selection: dict[str, str] = field(default_factory=dict)     # test / package -> why it was selected
    red_green: list[dict] = field(default_factory=list)  # {"test": id, "status": "proven" | "ineffective"}
    flaky: list[str] = field(default_factory=list)
    uncovered: list[str] = field(default_factory=list)   # "file:start-end" changed lines no test executed
    findings: list[dict] = field(default_factory=list)   # {"severity", "message", "evidence", "file", "line"}
    skipped: list[dict] = field(default_factory=list)    # {"what", "why"} verification steps not done
    static: dict = field(default_factory=dict)           # static checks of the changed files (StaticOutcome.to_dict())
    app: dict = field(default_factory=dict)              # run-and-observe check of the web app (AppCheckResult.to_card())
    security: dict = field(default_factory=dict)         # deterministic security gate (SecurityOutcome.to_dict())
    mutation: dict = field(default_factory=dict)         # mutation testing of the changed lines (MutationReport.to_dict())
    empty_runs: int = 0                                  # test runs that executed no test (not counted as runs)
    check_crashes: list[dict] = field(default_factory=list)   # {"text", "key", "params"}: a check crashed (not verified)
    source: str = "loop"                                 # loop | verification (who produced the richer data)
    test_command: str = ""                               # the exact command of the last test run ("" = unknown)
    # A change asked and nothing changed (engine/coding/verification/no_change.py): a "done" claim is then contradicted
    change_requested: bool = False
    project_changed: bool | None = None                  # None = unknown (never contradicts anything)
    # The request's property checks that failed after the last change (engine/coding/verification/properties/, LAB-3):
    # a "fixed" / "verified" / "done" claim is then contradicted (claims.py)
    property_failures: list[str] = field(default_factory=list)

    @property
    def last_run(self) -> TestRun | None:
        return self.test_runs[-1] if self.test_runs else None

    @property
    def tests_run(self) -> bool:
        return bool(self.test_runs)

    @property
    def tests_after_last_change(self) -> bool:
        return bool(self.last_run and self.last_run.after_last_edit)

    @property
    def verified_after_last_change(self) -> bool:
        """The final code was exercised: tests or an execution after the last edit (or nothing was edited)."""
        if self.last_execution_failure:
            return False
        if self.edits == 0:
            return self.tests_run or bool(self.executions_after_edit)
        return self.tests_after_last_change or bool(self.executions_after_edit)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_test_output(output: str, source: str = "agent") -> TestRun | None:
    """TestRun from the text of run_tests (None when no test ran, e.g. no tests recognized)."""
    match = SUMMARY_LINE.search(output or "")
    if not match:
        return None
    failing = []
    for _, entry in FAILURE_ENTRY.findall(output):
        first = entry.strip().splitlines()[0][:160] if entry.strip() else ""
        if first:
            failing.append(first)
    return TestRun(ok=match["status"] == "ALL PASSED", passed=int(match["passed"]), failed=int(match["failed"]),
                   errors=int(match["errors"]), skipped=int(match["skipped"]), failing=failing[:MAX_FAILING_SHOWN],
                   source=source, framework=match["framework"], full_suite=not TARGET_LINE.search(output))


def record_verification_run(loop, output: str, ok: bool) -> None:
    """Remembers a test run made by the automatic verification (not by a tool call of the agent)."""
    runs = getattr(loop, "verification_runs", None)
    if runs is None:
        runs = []
        try:
            loop.verification_runs = runs
        except AttributeError:
            return
    runs.append((len(getattr(loop, "tool_log", []) or []), output, ok))


def record_check_crash(loop, what: str, exc: BaseException) -> dict:
    """
    A check of the turn (final verification, before_finish hooks) crashed: it must not look like a clean finish.
    The entry reaches the verification card (skipped rows, status "unverified"), the delivery report (limits) and the
    claim check (correction block), and makes the turn trace be written. Never raises.
    """
    error = f"{what}: {type(exc).__name__}: {exc}"[:300]
    text = msg("Not verified: the check crashed ({error})", error=error)
    entry = {"text": str(text), **localization_fields(text)}
    try:
        crashes = loop.__dict__.setdefault("check_crashes", [])
        if entry not in crashes:
            crashes.append(entry)
        trace = getattr(loop, "trace", None)
        if trace is not None:
            trace.event("check_crashed", error)                 # a problem: the trace of the turn is written
    except Exception as inner:                                   # bookkeeping only
        logger.debug("Check crash not recorded: %s", inner)
    return entry


def record_unverified(loop, what: str, reason: str) -> dict:
    """
    A check of the turn gave no verdict (its answer unreadable or not a valid verdict, the checker failed): a
    "Not verified" skipped row of the verification card (status "partial"), never a clean pass. Never raises.
    """
    text = msg("Not verified ({what}): {reason}", what=what, reason=" ".join(str(reason or "").split())[:200])
    entry = {"text": str(text), **localization_fields(text)}
    try:
        gaps = loop.__dict__.setdefault("verification_gaps", [])
        if entry not in gaps:
            gaps.append(entry)
    except Exception as inner:                                   # bookkeeping only
        logger.debug("Verification gap not recorded: %s", inner)
    return entry


def collect_evidence(loop, extra_runs: list[TestRun] | None = None, verification: Any = None) -> TurnEvidence:
    """
    Evidence of the turn from the agent loop: tool log + outputs (same order), test runs of the automatic
    verification (loop.verification_runs) and, when given or installed, the verification package.
    """
    tool_log = list(getattr(loop, "tool_log", []) or [])
    outputs = list(getattr(loop, "tool_outputs", []) or [])
    injected = sorted(getattr(loop, "verification_runs", []) or [], key=lambda item: item[0])
    evidence = TurnEvidence()
    # Calls that changed files: recorded by the loop (any tool with edit_texts / changed_files); without that record
    # (older callers) the single-path edit tools (a refactor may have been a preview: not counted by name)
    edit_indexes = getattr(loop, "edit_log_indexes", None)
    events: list[tuple[str, bool, str, str, bool]] = []     # (tool, ok, output, source, changed files)
    position = 0
    for index, (name, ok) in enumerate(tool_log):
        while position < len(injected) and injected[position][0] <= index:
            events.append(("run_tests", injected[position][2], injected[position][1], "verification", False))
            position += 1
        edited = index in edit_indexes if edit_indexes is not None else bool(ok and name in PATH_EDIT_TOOLS)
        events.append((name, ok, outputs[index] if index < len(outputs) else "", "agent", edited))
    for _, output, ok in injected[position:]:
        events.append(("run_tests", ok, output, "verification", False))

    for name, ok, output, source, edited in events:
        if edited:
            evidence.edits += 1
            for run in evidence.test_runs:
                run.after_last_edit = False
            evidence.executions_after_edit = []
            evidence.last_execution_failure = {}
        elif name == "run_tests":
            run = parse_test_output(output, source)
            if run is None:
                if "no tests recognized" in (output or ""):
                    evidence.tests_available = False
                continue
            if run.empty:                                   # no test executed: not evidence of anything
                evidence.empty_runs += 1
                continue
            run.after_last_edit = True
            evidence.tests_available = True
            evidence.test_runs.append(run)
            evidence.last_execution_failure = {}
            command = COMMAND_LINE.search(output or "")
            evidence.test_command = command["command"].strip() if command else evidence.test_command
        elif name in EXECUTION_TOOLS:
            if ok:
                evidence.executions_after_edit.append(name)
                evidence.last_execution_failure = {}
            else:
                # An import/status command that succeeded earlier does not verify a later crashing application.
                error = next((line.strip() for line in reversed((output or "").splitlines())
                              if re.match(r"(?:\w+\.)*\w*(?:Error|Exception):", line.strip())), "")
                evidence.last_execution_failure = {"tool": name, "error": (error or "code execution failed")[:240]}
    evidence.test_command = str(getattr(loop, "last_test_command", "") or "") or evidence.test_command
    for run in extra_runs or []:
        evidence.test_runs.append(run)
    merge_verification(evidence, verification if verification is not None else getattr(loop, "verification", None))
    if evidence.empty_runs and not evidence.tests_after_last_change and not any(
            item.get("key") == NO_TESTS_REASON for item in evidence.skipped):
        reason = msg(NO_TESTS_REASON)
        evidence.skipped.append({"text": str(reason), **localization_fields(reason)})
    evidence.check_crashes = [dict(item) for item in getattr(loop, "check_crashes", None) or []
                              if isinstance(item, dict)]
    evidence.skipped += [dict(item) for item in getattr(loop, "verification_gaps", None) or []
                         if isinstance(item, dict) and item not in evidence.skipped]
    if getattr(loop, "blueprint_turn", None) is not None:      # the blueprint's audit / proofs: deterministic rows
        from engine.coding.blueprint import work
        evidence.findings += [row for row in work.findings(loop) if row not in evidence.findings]
    return evidence


def _items(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if hasattr(value, "to_dict"):
        try:
            return dict(value.to_dict())
        except Exception:
            return {}
    if hasattr(value, "__dataclass_fields__"):
        return asdict(value)
    return {key: getattr(value, key) for key in dir(value) if not key.startswith("_") and not callable(getattr(value, key))}


def merge_verification(evidence: TurnEvidence, source: Any) -> None:
    """
    Copies what the verification package knows (baseline, regressions, impact/full suite, red->green, flaky,
    uncovered lines, findings, skipped steps) into the evidence. `source` may be its VerificationSession
    (engine/coding/verification/session.py), a summary dict, or anything exposing summary()/to_dict().
    Unknown shapes are ignored: the evidence of the loop stays.
    """
    if source is None:
        return
    try:
        if hasattr(getattr(source, "evidence", None), "records"):
            _merge_session(evidence, source)
            return
        data = source.summary() if hasattr(source, "summary") and callable(source.summary) else _as_dict(source)
        data = _as_dict(data)
    except Exception as exc:
        logger.warning("Verification evidence not readable: %s", exc)
        return
    if not data:
        return
    evidence.source = "verification"
    evidence.baseline_failures = [str(x) for x in _items(data.get("baseline_failures") or data.get("pre_existing"))]
    evidence.test_selection = {str(k): str(v) for k, v in (data.get("test_selection") or {}).items()}
    evidence.regressions = [str(x) for x in _items(data.get("regressions"))]
    evidence.impact_status = str(data.get("impact_status") or data.get("impact") or "")
    evidence.full_suite_status = str(data.get("full_suite_status") or data.get("full_suite") or "")
    evidence.red_green = [_as_dict(x) for x in _items(data.get("red_green"))]
    evidence.flaky = [str(x) for x in _items(data.get("flaky"))]
    evidence.uncovered = [str(x) for x in _items(data.get("uncovered"))]
    evidence.findings = [_as_dict(x) for x in _items(data.get("findings"))]
    evidence.skipped = [x if isinstance(x, dict) else {"text": str(x)} for x in _items(data.get("skipped"))]
    for raw in _items(data.get("test_runs")):
        run = _as_dict(raw)
        if "ok" in run:
            evidence.test_runs.append(TestRun(
                ok=bool(run.get("ok")), passed=int(run.get("passed") or 0), failed=int(run.get("failed") or 0),
                errors=int(run.get("errors") or 0), skipped=int(run.get("skipped") or 0),
                failing=[str(x) for x in _items(run.get("failing"))][:MAX_FAILING_SHOWN],
                after_last_edit=bool(run.get("after_last_edit", True)), source=str(run.get("source") or "verification"),
                framework=str(run.get("framework") or "")))


# Kinds of the verification findings (engine/coding/verification/findings.py) and where the card shows them
SESSION_FINDING_KINDS = {"regression", "acceptance_pending", "not_yet_green", "ineffective_test", "static_error",
                         "app_error", "test_weakened"}                                                      # -> findings (to the agent)
# Security gate kinds: only the blocking ones become findings (the rest is in the card's "security" section)
SECURITY_FINDING_KINDS = {"secret_leak", "vulnerable_dependency", "insecure_code", "license_issue"}


def _ranges(numbers: list[int]) -> str:
    parts: list[list[int]] = []
    for number in sorted(set(numbers)):
        if parts and number == parts[-1][1] + 1:
            parts[-1][1] = number
        else:
            parts.append([number, number])
    return ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in parts)


def _merge_session(evidence: TurnEvidence, session: Any) -> None:
    """Evidence of a VerificationSession: its log replaces the loop's test runs (it records run_tests too)."""
    log = session.evidence
    records = [r for r in log.records if getattr(r, "kind", "test") == "test" and not getattr(r, "in_copy", False)
               and not getattr(r, "cached", False) and getattr(r, "source", "") != "baseline"]
    empty = [r for r in records if getattr(r, "no_tests", False)]
    records = [r for r in records if not getattr(r, "no_tests", False)]       # a run without tests proves nothing
    # A run killed by the time budget is "not run", not "failed" (summary() gives its reason)
    records = [r for r in records if not getattr(r, "timed_out", False)]
    evidence.empty_runs += len(empty)
    if records:
        evidence.test_runs = [TestRun(
            ok=bool(r.ok), passed=len(r.passed) or int((r.counts or {}).get("passed", 0)),
            failed=len(r.failed) or int((r.counts or {}).get("failed", 0)),
            errors=len(r.errored) or int((r.counts or {}).get("errors", 0)), skipped=len(r.skipped),
            failing=list(r.failing())[:MAX_FAILING_SHOWN], after_last_edit=r.edit_generation == log.generation,
            source=str(r.source), framework=str(r.framework), full_suite=bool(r.full_suite)) for r in records]
        evidence.tests_available = True
        evidence.test_command = str(getattr(records[-1], "command", "") or "") or evidence.test_command
    summary = log.summary()
    evidence.source = "verification"
    evidence.baseline_failures = sorted(set(summary.get("pre_existing_failures") or []) | set(log.baseline_failures))
    evidence.test_selection = dict(getattr(log, "test_selection", None) or {})
    evidence.regressions = list(summary.get("new_failures") or [])
    fresh_impact = [r for r in log.fresh_runs() if r.source in ("impact", "final") and not r.full_suite]
    evidence.impact_status = ("passed" if all(r.ok for r in fresh_impact) else "failed") if fresh_impact else ""
    full = summary.get("last_full_run")
    if summary.get("full_suite_after_last_edit"):
        evidence.full_suite_status = "passed" if full and full.get("ok") else "failed"
    elif full:
        evidence.full_suite_status = "not_run"                       # only before the last change
    evidence.skipped = [{"text": str(reason), **localization_fields(reason)} for reason in summary.get("skipped") or []]
    if summary.get("not_run_reason"):
        reason = summary["not_run_reason"]
        evidence.skipped.append({"text": str(reason), **localization_fields(reason)})
    for name in ("static", "app", "security", "mutation"):           # static / app / security checks (dicts or None)
        card = getattr(session, f"{name}_card", None)
        data = card() if callable(card) else None
        if isinstance(data, dict):
            setattr(evidence, name, data)
    report = getattr(session, "last_report", None)
    findings = list(getattr(report, "findings", []) or [])
    for proof in getattr(report, "proofs", []) or []:
        evidence.red_green += [{"test": t, "status": "proven"} for t in proof.get("effective") or []]
        evidence.red_green += [{"test": t, "status": "ineffective"} for t in proof.get("ineffective") or []]
    for finding in findings:
        kind = getattr(finding, "kind", "")
        if kind in SESSION_FINDING_KINDS or (kind in SECURITY_FINDING_KINDS and getattr(finding, "blocking", False)):
            evidence.findings.append(finding.to_dict())
        elif kind == "flaky":
            evidence.flaky += list(finding.test_ids)
        elif kind == "uncovered_lines":
            evidence.uncovered += [f"{name}:{_ranges(lines)}" for name, lines in (finding.lines or {}).items()]
        elif kind == "not_run":
            data = finding.to_dict()
            evidence.skipped.append({"text": str(finding.message), "key": data.get("message_key", ""),
                                     "params": data.get("message_params", {})})
        if kind == "pre_existing":
            evidence.baseline_failures = sorted(set(evidence.baseline_failures) | set(finding.test_ids))
