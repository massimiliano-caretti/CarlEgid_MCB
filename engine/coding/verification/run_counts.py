"""
Test counts read from the text of a test run, and the one definition of "no test evidence".

One parser for every place that only has the printed output of a run: the shell runs of the evidence log
(loop_hooks.shell_record), the Arena's custom test command (engine/agents/specialists/arena_runner/scoring.py
parse_test_counts) and the compaction's one-line outcome of a tool result (engine/agents/loop/task_state_compactor.py
_outcome). The evidence log (evidence.py RunRecord.no_tests) applies the same no_test_evidence rule to its structured
records, so "a run that executed no test proves nothing" means one thing everywhere (audit 2026-10-29, I220).

run_counts recognises the summaries of pytest ("3 passed, 1 failed, 2 errors in 0.1s"), jest / vitest
("Tests: 1 failed, 2 passed, 3 total"), cargo (every "test result:" line summed), unittest ("Ran 3 tests" + "OK" /
"FAILED (failures=1)"), CarlEgid's run_tests ("N passed, N failed, N errors"), mocha ("2 passing", "1 failing"),
node --test (its "# pass 5" / "ℹ pass 5" totals, TAP and spec) and
go ("--- PASS" / "--- FAIL" lines). {} when none is recognised: the number of tests is unknown (a generic command),
which is not the same as zero.

failing_names reads the NAMES (node ids) of the failing / erroring tests from the same outputs (pytest short summary
and verbose lines, unittest "FAIL:" / "ERROR:" headers, go "--- FAIL:", cargo "test x ... FAILED", jest "●",
vitest "FAIL file > test", mocha's "N failing" report); result_failing_names prefers the per-test ids of a run_tests
evidence record. The arena, agentless and try_candidates compare them with the baseline run: a test failing now that
was not failing before is introduced even when the total went down (engine/coding/strategies/arena.py
introduced_failures; owner decision 2026-10-29, I220).
"""

from __future__ import annotations

import re

EMPTY_EXIT_ZERO = {"go", "cargo", "node"}      # per-test runners that exit 0 when they ran no test (pytest: 5)

# Test counts printed by the common runners (pytest / jest / vitest / cargo / unittest summaries)
COUNT_WORD = re.compile(r"(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed)\b", re.IGNORECASE)
SUMMARY_LINE = re.compile(r"^(?:=+ .*\d+ (?:passed|failed|errors?|skipped)\b.*|.*\d+ (?:passed|failed|errors?)\b.*\bin [\d.]+s.*|"
                          r"\s*Tests:\s+.*\d+ total.*|test result: .*\d+ passed.*)$", re.MULTILINE | re.IGNORECASE)
UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in [\d.]+s\s*\n+\s*(OK|FAILED)(?: \(([^)]*)\))?", re.MULTILINE)
RUN_TESTS_SUMMARY = re.compile(r"\b(\d+) passed, (\d+) failed, (\d+) errors\b")      # CarlEgid's run_tests tool
MOCHA_LINE = re.compile(r"^[ \t]*(\d+) (passing|failing|pending)\b", re.MULTILINE)
GO_RESULT = re.compile(r"^[ \t]*--- (PASS|FAIL|SKIP):", re.MULTILINE)
GO_PACKAGE_OK = re.compile(r"^ok[ \t]+(?!\d+\b)\S+[ \t]+(?:[\d.]+s|\(cached\))(?!.*\[no tests to run\])", re.MULTILINE)
NODE_TOTAL = re.compile(r"^(?:#|ℹ) (pass|fail|cancelled|skipped|todo) (\d+)[ \t]*$", re.MULTILINE)
NODE_PASSED = re.compile(r"^(?:ok \d+ - |✔ )(.+?)(?: \([\d.]+m?s\))?[ \t]*$", re.MULTILINE)
NODE_FILE = re.compile(r"\.[cm]?[jt]sx?$")
# Runs that say they executed no test: pytest, unittest, jest / vitest, go, cargo, mocha (one line is enough)
NO_TESTS_DECLARED = re.compile(
    r"\b(?:0|no) tests? (?:collected|ran|run|found|executed|to run)\b|\bcollected 0 items\b|\bran 0 tests\b|"
    r"\brunning 0 tests\b|\bno test files\b|\bno test suites? found\b|\bno tests were found\b|"
    r"^[ \t]*Tests:\s+0 total|^[ \t]*0 passing\b", re.IGNORECASE | re.MULTILINE)


def run_counts(output: str) -> dict[str, int]:
    """{passed, failed, errors, skipped} from the LAST summary line of a test run ({} when there is none)."""
    text = output or ""
    lines = SUMMARY_LINE.findall(text)
    if lines:
        counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
        # cargo prints one "test result:" per test binary (unit, integration, doc tests): all of them count, not only
        # the last one, usually the doc tests (review 2026-10-29)
        cargo = [line for line in lines if line.lstrip().lower().startswith("test result:")]
        for number, word in COUNT_WORD.findall("\n".join(cargo) if cargo else lines[-1]):
            word = word.lower()
            key = {"error": "errors", "xfailed": "skipped", "xpassed": "passed"}.get(word, word)
            counts[key] = counts.get(key, 0) + int(number)
        return counts
    matches = list(UNITTEST_RAN.finditer(text))
    if matches:
        ran, status, details = int(matches[-1].group(1)), matches[-1].group(2), matches[-1].group(3) or ""
        found = {key: int(value) for key, value in re.findall(r"(failures|errors|skipped)=(\d+)", details)}
        failed, errors, skipped = found.get("failures", 0), found.get("errors", 0), found.get("skipped", 0)
        if status == "FAILED" and not (failed or errors):
            failed = 1
        return {"passed": max(0, ran - failed - errors - skipped), "failed": failed, "errors": errors, "skipped": skipped}
    summaries = RUN_TESTS_SUMMARY.findall(text)
    if summaries:
        passed, failed, errors = (int(value) for value in summaries[-1])
        return {"passed": passed, "failed": failed, "errors": errors, "skipped": 0}
    mocha = MOCHA_LINE.findall(text)
    if mocha:
        found = {word: int(number) for number, word in mocha}        # the last of each: the final report
        return {"passed": found.get("passing", 0), "failed": found.get("failing", 0), "errors": 0,
                "skipped": found.get("pending", 0)}
    node = dict(NODE_TOTAL.findall(text))                            # the last of each: the whole run
    if "pass" in node and "fail" in node:
        found = {key: int(value) for key, value in node.items()}
        return {"passed": found["pass"], "failed": found["fail"], "errors": found.get("cancelled", 0),
                "skipped": found.get("skipped", 0) + found.get("todo", 0)}
    results = GO_RESULT.findall(text)
    if results:
        return {"passed": results.count("PASS"), "failed": results.count("FAIL"), "errors": 0,
                "skipped": results.count("SKIP")}
    return {}


def declares_no_tests(output: str) -> bool:
    """The output says the run executed no test ("collected 0 items", "[no test files]", cargo "running 0 tests"...).
    A go run where another package printed "ok" did run tests (only their number is unknown)."""
    text = output or ""
    return bool(NO_TESTS_DECLARED.search(text)) and not GO_PACKAGE_OK.search(text)


def go_packages_ok(output: str) -> bool:
    """`go test` without -v names no test: its "ok <package> 0.01s" lines say that the tests of a package ran and passed."""
    return bool(GO_PACKAGE_OK.search(output or ""))


def only_files_passed(output: str) -> bool:
    """node --test with a name filter that matches nothing reports each file as one passing "test"."""
    names = NODE_PASSED.findall(output or "")
    return bool(names) and all(NODE_FILE.search(name) for name in names)


def executed(counts: dict[str, int]) -> int:
    """Tests that really ran in counts (passed + failed + errors; skipped ones excluded)."""
    return sum(int(counts.get(key) or 0) for key in ("passed", "failed", "errors"))


def no_test_evidence(executed_tests: int, exit_code: int | None, framework: str = "", *, counted: bool = False,
                     skipped: bool = False, declared: bool = False) -> bool:
    """
    A test run that proves nothing because it executed no test (the shared definition). executed_tests: tests that
    ran (passed + failed + errors); counted: the run gave explicit counts (all zero here); skipped: some tests were
    skipped; declared: its output says that no test ran (declares_no_tests). Empty: pytest's exit code 5, only skipped
    tests, explicit zero counts or a declaration with a clean exit, a per-test runner (EMPTY_EXIT_ZERO) that exited 0
    without counts. A run whose number of tests is unknown (no counts, no declaration) is not "empty", and a failing
    exit code is not either (the run failed), except pytest's 5.
    """
    if executed_tests:
        return False
    if exit_code == 5 and framework == "pytest":
        return True
    if exit_code == 0 and framework in EMPTY_EXIT_ZERO and not counted:
        return True             # a runner that lists each test and exits 0 on none listed none: `go test` without
        #                         test files, cargo "running 0 tests", node --test (review 2026-10-29)
    return skipped or ((counted or declared) and exit_code in (0, None))


def failing_tests(output: str) -> int:
    """Failed + errored tests of the run's recognised summary (0 without one): any of them makes it a failed run."""
    counts = run_counts(output)
    return int(counts.get("failed") or 0) + int(counts.get("errors") or 0)


# --------------------------------------------------------------------------- #
# Names (node ids) of the failing / erroring tests printed in a run (owner decision 2026-10-29, I220)
# --------------------------------------------------------------------------- #

MAX_FAILING_NAMES = 200            # stored per run; beyond it the list is incomplete and the count rule decides
# One pass over the text, one alternative per runner: pytest short summary ("FAILED path::test[param] - reason",
# "ERROR path - ImportError", printed by default, -rfE) and verbose lines ("path::test FAILED [ 50%]"); unittest
# ("FAIL: test_x (module.Class)", 3.11+: "(module.Class.test_x)", subtests "(i=1)"); go ("--- FAIL: TestX/sub");
# cargo ("test a::b ... FAILED"); jest ("● Suite › test", not "● Console" / "● Test suite failed to run");
# vitest (" FAIL  file > suite > test"). unittest's own "FAILED (failures=1)" is not a name.
FAILING_NAME = re.compile(
    r"^(?:FAILED|ERROR) (?!\()(?P<pytest>[^\s\[]+(?:\[.*?\])?)(?: - .*)?[ \t]*$"
    r"|^(?P<verbose>[^\s\[]+::[^\s\[]+(?:\[.*?\])?) (?:FAILED|ERROR)\b"
    r"|^(?:FAIL|ERROR): (?P<ut_test>\S+) \((?P<ut_where>[^)\s]+)\)(?P<ut_sub> \([^\n]*\))?[ \t]*$"
    r"|^[ \t]*--- FAIL: (?P<go>\S+)"
    r"|^test (?P<cargo>\S.*?) \.\.\. FAILED\b"
    r"|^[ \t]*● (?!Console\b|Test suite failed to run\b)(?P<jest>\S.*?)[ \t]*$"
    r"|^[ \t]*FAIL[ \t]+(?P<vitest>\S+ > .+?)[ \t]*$", re.MULTILINE)
NODE_NOT_OK = re.compile(r"^[ \t]*not ok \d+ - (?P<name>.+?)[ \t]*$(?P<block>(?:\n(?![ \t]*(?:not )?ok \d+ - |[ \t]*# Subtest:).*){0,12})",
                         re.MULTILINE)
NODE_SPEC_FAILED = re.compile(r"^test at \S.*\n✖ (?P<name>.+?)(?: \([\d.]+m?s\))?[ \t]*$(?P<block>(?:\n.*){0,2})", re.MULTILINE)
NODE_PARENT = re.compile(r"subtestsFailed|\d+ subtests? failed")          # a group fails because of the tests in it
NAME_MARKERS = ("FAIL", "ERROR", "●")          # a run without any of them names no failing test (no regex pass)
MOCHA_FAILING = re.compile(r"^[ \t]*\d+ failing[ \t]*$", re.MULTILINE)
MOCHA_ENTRY = re.compile(r"^[ \t]*\d+\) (.+?)[ \t]*$")


def _mocha_names(text: str) -> list[str]:
    """Mocha's failure report after "N failing": "1) Suite" + the nested titles, the last one ending with ":"."""
    found = list(MOCHA_FAILING.finditer(text))
    if not found:
        return []
    names: list[str] = []
    lines = text[found[-1].end():].splitlines()
    index = 0
    while index < len(lines):
        entry = MOCHA_ENTRY.match(lines[index])
        index += 1
        if not entry:
            continue
        parts, part = [], entry.group(1)
        while True:
            parts.append(part.rstrip(":").strip())
            if part.endswith(":") or index >= len(lines) or not lines[index].strip():
                break
            part = lines[index].strip()
            index += 1
        names.append(" ".join(parts))
    return names


def failing_names(output: str, failing: int | None = None, limit: int = MAX_FAILING_NAMES) -> list[str] | None:
    """
    Names of the failing / erroring tests printed in a run (deduplicated in order, at most `limit`), or None when the
    output names none of them: the names are not available and the callers fall back to the counts. failing: the
    run's failed + errors when known (0: [] whatever the text says).
    """
    if failing == 0:
        return []
    text = output or ""
    names: dict[str, None] = {}
    if any(marker in text for marker in NAME_MARKERS):
        for match in FAILING_NAME.finditer(text):
            groups = match.groupdict()
            if groups["ut_test"]:
                test, where = groups["ut_test"], groups["ut_where"]
                name = (where if where.endswith("." + test) else f"{where}.{test}") + (groups["ut_sub"] or "")
            else:
                name = next(value for key, value in groups.items() if value and not key.startswith("ut_"))
            names[name.strip()] = None
            if len(names) >= limit:
                break
    if "not ok " in text or "✖ " in text:
        for pattern in (NODE_NOT_OK, NODE_SPEC_FAILED):
            for match in pattern.finditer(text):
                if len(names) < limit and not NODE_PARENT.search(match["block"]):
                    names[match["name"]] = None
    if "failing" in text and len(names) < limit:
        for name in _mocha_names(text):
            names[name] = None
    return list(names)[:limit] or None


def result_failing_names(result, failing: int) -> list[str] | None:
    """
    Names of the failing tests of a run_tests ToolResult: the per-test ids of its evidence record (junit, adapters:
    result.test_record), else the names printed in its text; None when unknown (the count rule decides).
    """
    if not failing:
        return []
    record = getattr(result, "test_record", None)
    ids = [str(i) for i in (record.failing() if record is not None else []) if not str(i).startswith("[run]::")]
    if ids:
        return list(dict.fromkeys(ids))[:MAX_FAILING_NAMES]
    return failing_names(getattr(result, "output", "") or "", failing)


def script_of_tests(program: str, arguments: list[str]) -> bool:
    """`python manage.py test` (Django) and `python tests/runtests.py`: a program of the project that runs its tests."""
    if not re.fullmatch(r"python[\d.]*", program) or not arguments:
        return False
    script = arguments[0].rsplit("/", 1)[-1]
    return script in ("runtests.py", "run_tests.py") or (script == "manage.py" and arguments[1:2] == ["test"])
