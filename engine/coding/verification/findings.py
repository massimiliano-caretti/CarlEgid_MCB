"""
Structured findings of the verification layer.

A finding is one thing the verification learned about the changes of the turn:

  regression        tests that fail because of the changes (blocking: the model is asked to fix them)
  pre_existing      tests that were already failing before the turn (reported, not blocking)
  acceptance_pending  tests written in this turn that fail BEFORE any source edit of the turn: acceptance tests
                    written first fail as expected until the behaviour is implemented (reported, not blocking)
  not_yet_green     tests written in this turn that still fail AFTER a source edit (not blocking after an edit batch,
                    blocking at the final check: the model must make them pass or fix them before finishing)
  ineffective_test  new or changed tests that also pass WITHOUT the code change: they do not test it (blocking;
                    not blocking for a negative case, a test that only asserts what must NOT happen: it passes on
                    the old code by nature, see redgreen.negative_case)
  test_weakened     pre-existing tests the turn removed, skipped, emptied or asserted less, expected values changed
                    with the code under test, backup / duplicate test files (integrity_guard.py; blocking ONCE,
                    informational when the request asks to change the tests)
  flaky             tests that failed once and passed when re-run alone (reported, not blocking)
  uncovered_lines   changed lines that no test executed (coverage tool available, level "thorough")
  not_run           something was not verified, with the reason (no framework, budget, not applicable)
  static_error      NEW syntax/type errors in the changed files (linters, compilers, parsers; blocking)
  static_warning    NEW lint warnings in the changed files (reported, not blocking)
  app_error         the web app shows uncaught JavaScript errors or a blank page (blocking), or did not start
                    (not blocking: it may depend on the environment)
  app_warning       console errors or failed same-origin requests of the web app (reported, not blocking)
  -- deterministic security / quality gate (security_gate.py, mutation.py) --
  secret_leak            a NEW secret (API key, token, private key, password) in a changed file that is not a
                         gitignored .env-like file (blocking; the value is always masked)
  vulnerable_dependency  known vulnerabilities of the dependencies (blocking only for NEW high/critical packages)
  insecure_code          NEW SAST issues (blocking only for high, clear-cut patterns; the rest are warnings)
  license_issue          new dependencies whose license is not in the allow list or unknown (warning; blocking
                         when agent.security_license_blocking)
  surviving_mutant       mutants of the changed lines that the tests do not catch (never blocking)

`message` is a msg() text (translatable, for the interface); `details` is plain English for the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import localization_fields, msg

REGRESSION, PRE_EXISTING, INEFFECTIVE_TEST = "regression", "pre_existing", "ineffective_test"
ACCEPTANCE_PENDING, NOT_YET_GREEN = "acceptance_pending", "not_yet_green"       # new tests of the turn that fail
TEST_WEAKENED = "test_weakened"                                                   # integrity_guard.py
NEW_TEST_KINDS = (ACCEPTANCE_PENDING, NOT_YET_GREEN)
FLAKY, UNCOVERED_LINES, NOT_RUN = "flaky", "uncovered_lines", "not_run"
STATIC_ERROR, STATIC_WARNING = "static_error", "static_warning"          # static_checks.py
APP_ERROR, APP_WARNING = "app_error", "app_warning"                      # app_check.py
SECRET_LEAK, VULNERABLE_DEPENDENCY = "secret_leak", "vulnerable_dependency"       # security_gate.py
INSECURE_CODE, LICENSE_ISSUE = "insecure_code", "license_issue"                   # security_gate.py
SURVIVING_MUTANT = "surviving_mutant"                                             # mutation.py
SECURITY_KINDS = (SECRET_LEAK, VULNERABLE_DEPENDENCY, INSECURE_CODE, LICENSE_ISSUE)
KINDS = (REGRESSION, PRE_EXISTING, ACCEPTANCE_PENDING, NOT_YET_GREEN, INEFFECTIVE_TEST, TEST_WEAKENED, FLAKY,
         UNCOVERED_LINES, NOT_RUN, STATIC_ERROR, STATIC_WARNING, APP_ERROR, APP_WARNING, *SECURITY_KINDS, SURVIVING_MUTANT)
BLOCKING_KINDS = frozenset({REGRESSION, INEFFECTIVE_TEST, TEST_WEAKENED, STATIC_ERROR, APP_ERROR, SECRET_LEAK})
SEVERITY = {REGRESSION: "error", INEFFECTIVE_TEST: "warning", TEST_WEAKENED: "error", FLAKY: "warning", PRE_EXISTING: "info",
            ACCEPTANCE_PENDING: "info", NOT_YET_GREEN: "warning",
            UNCOVERED_LINES: "info", NOT_RUN: "info", STATIC_ERROR: "error", STATIC_WARNING: "warning",
            APP_ERROR: "error", APP_WARNING: "warning", SECRET_LEAK: "error", VULNERABLE_DEPENDENCY: "warning",
            INSECURE_CODE: "warning", LICENSE_ISSUE: "warning", SURVIVING_MUTANT: "info"}
MAX_DETAILS_CHARS = 2500


@dataclass
class Finding:
    kind: str
    message: str                                     # msg() text for the user
    test_ids: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)   # relative to the project root
    details: str = ""                                # failure text / reason, for the model (English)
    lines: dict[str, list[int]] = field(default_factory=dict)   # uncovered_lines: file -> line numbers
    severity: str = ""
    confirmed: bool = True                           # False: classification not proven (e.g. no baseline)
    block: bool | None = None                        # overrides the kind (an app_error that may be the environment)

    def __post_init__(self) -> None:
        self.severity = self.severity or SEVERITY.get(self.kind, "info")

    @property
    def blocking(self) -> bool:
        return self.block if self.block is not None else self.kind in BLOCKING_KINDS

    def to_dict(self) -> dict[str, Any]:
        data = {"kind": self.kind, "severity": self.severity, "test_ids": list(self.test_ids), "files": list(self.files),
                "message": str(self.message), "details": self.details[:MAX_DETAILS_CHARS], "blocking": self.blocking,
                "confirmed": self.confirmed}
        if self.lines:
            data["lines"] = {name: list(numbers) for name, numbers in self.lines.items()}
        data.update(localization_fields(self.message, "message_"))
        return data

    def for_model(self) -> str:
        """One block of plain English for the fix note."""
        head = f"- [{self.kind}] {self.message}"
        if self.test_ids:
            shown = self.test_ids[:8]
            head += "\n  tests: " + ", ".join(shown) + (f" (+{len(self.test_ids) - len(shown)} more)" if len(self.test_ids) > len(shown) else "")
        if self.lines:
            head += "\n  lines: " + "; ".join(f"{name}: {_ranges(numbers)}" for name, numbers in list(self.lines.items())[:6])
        elif self.files:
            head += "\n  files: " + ", ".join(self.files[:8])
        if self.details:
            head += "\n  " + self.details[:MAX_DETAILS_CHARS].replace("\n", "\n  ")
        return head


def _ranges(numbers: list[int]) -> str:
    """[1, 2, 3, 7] -> '1-3, 7'."""
    parts: list[list[int]] = []
    for number in sorted(set(numbers)):
        if parts and number == parts[-1][1] + 1:
            parts[-1][1] = number
        else:
            parts.append([number, number])
    return ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in parts)


# --------------------------------------------------------------------------- #
# Constructors (one msg() template per kind: they are translated in interface/i18n)
# --------------------------------------------------------------------------- #

def regression(test_ids: list[str], details: str = "", files: list[str] | None = None, confirmed: bool = True) -> Finding:
    return Finding(REGRESSION, msg("{count} test(s) fail after the changes", count=len(test_ids)), list(test_ids),
                   files or [], details, confirmed=confirmed)


def pre_existing(test_ids: list[str], details: str = "") -> Finding:
    return Finding(PRE_EXISTING, msg("{count} test(s) were already failing before the changes", count=len(test_ids)),
                   list(test_ids), [], details)


def acceptance_pending(test_ids: list[str], details: str = "") -> Finding:
    """New tests failing before any source edit of the turn: the expected state of acceptance tests written first."""
    return Finding(ACCEPTANCE_PENDING, msg("{count} new test(s) fail as expected until the behaviour is implemented",
                                           count=len(test_ids)), list(test_ids), [],
                   "Your new tests fail as expected: no source file has changed yet. Keep them as they are and "
                   "implement until they pass (do not weaken their expectations to match the current code).\n" + details)


PINS_CURRENT_ADVICE = ("These tests must pass on the CURRENT code, which is the reference and must not change: each "
                       "failure is a wrong expectation in the test. Change the test to the value the run shows "
                       "(actual), or drop the case; never change the code.\n")


def not_yet_green(test_ids: list[str], details: str = "", final: bool = False, advice: str = "") -> Finding:
    """New tests still failing after a source edit: blocking only at the final check (final=True)."""
    advice = advice or ("Your new tests still fail after your changes: they must pass before you finish. Fix the code "
                        "(or the tests, only if their expectations are wrong).\n" if final else
                        "Your new tests still fail after your edits so far: keep implementing until they pass (they "
                        "must be green before you finish).\n")
    return Finding(NOT_YET_GREEN, msg("{count} new test(s) do not pass yet", count=len(test_ids)), list(test_ids), [],
                   advice + details, severity="error" if final else "warning", block=final)


def ineffective_test(test_ids: list[str], files: list[str], negative: bool = False, proven: bool = False) -> Finding:
    """
    negative=True: tests that only assert what must NOT happen pass on the old code by nature (not blocking).
    proven=True: another new test of the turn already fails on the old code and passes now, so the change is proven;
    these extra tests are still reported (a warning: one may be a weak positive) but never block the turn. Measured 2026-11-23 (lean-9b m01): a correct
    fix at ~50 s, then this finding blocked on extra tests that rightly passed on the old code until the turn timed out.
    """
    if proven and not negative:
        return Finding(INEFFECTIVE_TEST, msg("{count} extra test(s) also pass without the code change (another new "
                                             "test proves it)", count=len(test_ids)), list(test_ids), files,
                       "These extra tests pass on the old code too. Another new test fails on the old code and passes "
                       "now, so the change is proven and this does not block; if one of them was meant to test the new "
                       "behaviour, make it assert it (it must fail on the old code).", severity="warning", block=False)
    if negative:
        return Finding(INEFFECTIVE_TEST, msg("{count} negative-case test(s) also pass without the code change (they "
                                             "assert what must not happen)", count=len(test_ids)), list(test_ids), files,
                       "These tests only assert what must NOT happen (a negative case) and pass on the old code too: "
                       "expected, not a problem. Keep them; make sure a positive test asserts the new behaviour.",
                       severity="info", block=False)
    return Finding(INEFFECTIVE_TEST, msg("{count} new or changed test(s) also pass without the code change: they do not "
                                         "test it", count=len(test_ids)), list(test_ids), files,
                   "These tests pass both with and without your source change, so they would not catch the bug. "
                   "Make them assert the new behaviour (they must fail on the old code).")


def test_weakened(problems: list[tuple[str, str]], details: str, blocking: bool, informational: bool) -> Finding:
    """
    problems: (file, problem) of integrity_guard.turn_problems; details: integrity_guard.details_text. informational:
    the request asked to change the tests; blocking False once the finding was given back to the model.
    """
    files = sorted({file for file, _ in problems})
    if informational:
        return Finding(TEST_WEAKENED, msg("{count} change(s) to the existing tests, as the request asked",
                                          count=len(problems)), [], files, details, severity="info", block=False)
    return Finding(TEST_WEAKENED, msg("{count} change(s) weaken the existing tests (removed, skipped or emptied "
                                      "tests, fewer assertions, backup copies)", count=len(problems)), [], files,
                   details, block=blocking)


def flaky(test_ids: list[str]) -> Finding:
    return Finding(FLAKY, msg("{count} test(s) failed once and passed when re-run (flaky)", count=len(test_ids)),
                   list(test_ids), [], "Failed in the run, passed when re-run alone and with the same tests: not caused by the changes.")


def uncovered_lines(lines: dict[str, list[int]]) -> Finding:
    count = sum(len(v) for v in lines.values())
    return Finding(UNCOVERED_LINES, msg("{count} changed line(s) are not executed by any test", count=count), [],
                   sorted(lines), "", lines=lines)


def not_run(reason: str, what: str = "") -> Finding:
    """reason: short English reason (also shown to the user as the parameter of the message)."""
    if what:
        return Finding(NOT_RUN, msg("Not verified ({what}): {reason}", what=what, reason=reason), details=reason)
    return Finding(NOT_RUN, msg("Not verified: {reason}", reason=reason), details=reason)


def static_error(tool: str, problems: list[str], files: list[str]) -> Finding:
    """problems: "file:line: [tool] code message" lines (NEW in the turn: pre-existing ones are not reported)."""
    return Finding(STATIC_ERROR, msg("{count} new error(s) found by {tool}", count=len(problems), tool=tool), [],
                   sorted(set(files)), "\n".join(problems))


def static_warning(tool: str, problems: list[str], files: list[str]) -> Finding:
    return Finding(STATIC_WARNING, msg("{count} new warning(s) found by {tool}", count=len(problems), tool=tool), [],
                   sorted(set(files)), "\n".join(problems))


def app_uncaught(errors: list[str], url: str) -> Finding:
    return Finding(APP_ERROR, msg("The app has {count} uncaught JavaScript error(s)", count=len(errors)),
                   details=f"Opened {url} in a headless browser:\n" + "\n".join(f"- {e}" for e in errors))


def app_blank(url: str, details: str = "") -> Finding:
    return Finding(APP_ERROR, msg("The page of the app is blank"),
                   details=f"{url} rendered no visible content (empty body). {details}".strip())


def app_not_started(reason: str, details: str = "") -> Finding:
    """Not blocking: a missing dependency or a busy resource of the machine is not a bug of the turn."""
    return Finding(APP_ERROR, msg("The app did not start: {reason}", reason=reason), details=details or reason,
                   block=False, confirmed=False)


def app_warning(console_errors: list[str], failed_requests: list[str], url: str) -> Finding:
    lines = [f"- console: {e}" for e in console_errors] + [f"- request: {r}" for r in failed_requests]
    return Finding(APP_WARNING, msg("The app logged {errors} console error(s) and {requests} failed request(s)",
                                    errors=len(console_errors), requests=len(failed_requests)),
                   details=f"Opened {url} in a headless browser:\n" + "\n".join(lines))


# --------------------------------------------------------------------------- #
# Deterministic security / quality gate (security_gate.py, mutation.py)
# --------------------------------------------------------------------------- #

def secret_leak(problems: list[str], files: list[str], lines: dict[str, list[int]] | None = None) -> Finding:
    """problems: "file:line: description (masked value)" lines: the secret itself is never in a finding."""
    from engine.coding.verification.security_gate import SECRET_ADVICE
    return Finding(SECRET_LEAK, msg("{count} secret(s) written into the project files", count=len(problems)), [],
                   sorted(set(files)), "\n".join(problems) + "\n" + SECRET_ADVICE, lines=dict(lines or {}))


def with_fixes(details: str, kind: str) -> str:
    """
    The canonical fix of each security finding next to it (engine/coding/assist/security_fixes.py): a "Fix: ..." line
    after every "file:line: [tool rule] message" line (once per rule and language, at most MAX_REMEDIES_PER_TEXT),
    or one kind-level "Fix: ..." line when no line has its own. Deterministic: the same findings give the same text.
    """
    from engine.coding.assist.security_fixes import remedy_text, with_remedies

    annotated = with_remedies(details)
    if annotated != details:
        return annotated
    fix = remedy_text(kind=kind)
    return f"{details}\nFix: {fix}" if fix else details


def vulnerable_dependency(problems: list[str], blocking: bool) -> Finding:
    if blocking:
        return Finding(VULNERABLE_DEPENDENCY, msg("{count} new dependency(ies) with high or critical vulnerabilities",
                                                  count=len(problems)),
                       details=with_fixes("\n".join(problems) + "\nThese dependencies were added in this turn.",
                                          VULNERABLE_DEPENDENCY), severity="error", block=True)
    return Finding(VULNERABLE_DEPENDENCY, msg("{count} known vulnerability(ies) in the dependencies", count=len(problems)),
                   details=with_fixes("\n".join(problems), VULNERABLE_DEPENDENCY), block=False)


def insecure_code(problems: list[str], files: list[str], blocking: bool) -> Finding:
    if blocking:
        return Finding(INSECURE_CODE, msg("{count} new insecure code pattern(s)", count=len(problems)), [],
                       sorted(set(files)), with_fixes("\n".join(problems), INSECURE_CODE), severity="error", block=True)
    return Finding(INSECURE_CODE, msg("{count} new possible security issue(s) in the changed code", count=len(problems)),
                   [], sorted(set(files)), with_fixes("\n".join(problems), INSECURE_CODE), block=False)


def license_issue(problems: list[str], blocking: bool = False) -> Finding:
    return Finding(LICENSE_ISSUE, msg("{count} new dependency(ies) with a license to check", count=len(problems)),
                   details=with_fixes("\n".join(problems) + "\nAllowed by the policy: permissive and weak copyleft "
                                      "licenses (agent.security_license_allow).", LICENSE_ISSUE),
                   severity="error" if blocking else "warning", block=blocking)


def surviving_mutants(problems: list[str], lines: dict[str, list[int]], score: float | None) -> Finding:
    """problems: "file:line: mutation" lines of the mutants no test caught."""
    return Finding(SURVIVING_MUTANT, msg("The tests do not catch {count} change(s) of the changed code", count=len(problems)),
                   [], sorted(lines), "Tests do not catch:\n" + "\n".join(problems) +
                   (f"\nMutation score: {score:.0%}." if score is not None else ""), lines=dict(lines), block=False)
