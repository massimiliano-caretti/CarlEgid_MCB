"""
Results of the build/test adapters (build_adapters.py): parse_adapter and the report / output parsers
(JUnit XML, TRX, ctest, rspec JSON, dart JSON, mix, minitest, julia, swift, bazel, workspace packages).
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.verification.adapters.common import ERROR, FAILED, MAX_FAILURE_CHARS, PACKAGE_MARK, PASSED, SKIPPED
from engine.coding.verification.adapters.commands import _manifest_files

if TYPE_CHECKING:
    from engine.coding.verification.frameworks import Framework, RunOutcome


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #

def parse_adapter(framework: "Framework", code: int, output: str, report: Path | None, cwd: Path) -> "RunOutcome":
    from engine.coding.verification.frameworks import RunOutcome
    name = framework.name
    if name in ("maven", "gradle"):
        files, _ = _manifest_files(report, cwd)
        return parse_junit_files(files, cwd, style="class")
    if name == "dotnet":
        files, _ = _manifest_files(report, cwd)
        outcome = RunOutcome()
        for path in files:
            merge_outcome(outcome, parse_trx(path))
        return outcome
    if name == "ctest":
        if report is not None and report.is_file():
            return parse_junit_files([report], cwd, style="ctest")
        return parse_ctest_text(output)
    if name == "phpunit":
        return parse_junit_files([report] if report else [], cwd, style="file")
    if name in ("deno", "bun"):
        return parse_junit_files([report] if report else [], cwd, style="file")
    if name == "swift":
        if report is not None and report.is_file():
            outcome = parse_junit_files([report], cwd, style="swift")
            if outcome.statuses:
                return outcome
        return parse_swift_text(output)
    if name == "rspec":
        return parse_rspec_json(report, cwd) if report is not None else RunOutcome()
    if name in ("dart", "flutter"):
        return parse_dart_json(output, cwd)
    if name == "mix":
        return parse_mix(output)
    if name == "minitest":
        return parse_minitest(output)
    if name == "julia":
        return parse_julia(output)
    if name == "bazel":
        return parse_bazel(output, cwd)
    if name == "jsworkspace":
        return parse_workspace_output(output)
    return RunOutcome()


def merge_outcome(target: "RunOutcome", other: "RunOutcome") -> None:
    target.statuses.update(other.statuses)
    target.failures.update(other.failures)
    for key, value in other.durations.items():
        target.durations[key] = target.durations.get(key, 0.0) + value


def _relative_file(raw: str, cwd: Path) -> str:
    raw = (raw or "").replace("\\", "/").removeprefix("file://")
    if not raw:
        return ""
    path = Path(raw)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(cwd.resolve()).as_posix()
        except (ValueError, OSError):
            return path.as_posix()
    return raw.removeprefix("./")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _case_status(case: ElementTree.Element) -> tuple[str, ElementTree.Element | None]:
    children = {_local(child.tag): child for child in case}
    status = (case.get("status") or "").lower()
    if "skipped" in children or status in ("disabled", "notrun", "skipped"):
        return SKIPPED, None
    if "failure" in children:
        return FAILED, children["failure"]
    if "error" in children:
        return ERROR, children["error"]
    if status == "fail":
        return FAILED, None
    return PASSED, None


def _failure_text(problem: ElementTree.Element | None, case: ElementTree.Element) -> str:
    parts = []
    if problem is not None:
        parts += [problem.get("message") or "", problem.text or ""]
    for child in case:
        if _local(child.tag) in ("system-out", "system-err") and (child.text or "").strip():
            parts.append(child.text or "")
    text = "\n".join(p.strip() for p in parts if p and p.strip())
    lines = text.splitlines()
    if len(lines) > 40:                                    # long stack traces: the head carries the assertion
        text = "\n".join(lines[:30] + ["..."] + lines[-5:])
    return text[:MAX_FAILURE_CHARS]


def junit_case_id(style: str, case: ElementTree.Element, suites: list[ElementTree.Element], cwd: Path) -> str:
    name = (case.get("name") or "").strip()
    classname = (case.get("classname") or case.get("class") or "").strip()
    if style == "ctest":
        return f"ctest::{name}"
    if style == "class":
        name = re.sub(r"\(\)$", "", name)
        return f"{classname}::{name}" if classname else name
    if style == "swift":
        owner = classname.split(".")[-1] if classname else ""
        return f"{owner}/{name}" if owner else name
    # file style: file :: nested describe/suite names > name
    file = case.get("file") or ""
    for suite in reversed(suites):
        file = file or suite.get("file") or ""
    if not file:
        for suite in suites:
            candidate = suite.get("name") or ""
            if re.search(r"\.[\w]+$", candidate) and ("/" in candidate or "." in candidate):
                file = candidate
                break
    if not file and classname and re.search(r"\.(php|[cm]?[jt]sx?|rb|py|dart)$", classname):
        file = classname
    relative = _relative_file(file, cwd)
    nested = []
    start = next((index for index, suite in enumerate(suites) if suite.get("file") or (
        relative and _relative_file(suite.get("name") or "", cwd) == relative)), None)
    for suite in suites[start + 1:] if start is not None else []:       # describe blocks below the file's suite
        suite_name = suite.get("name") or ""
        if suite_name and "::" not in suite_name and not re.search(r"\.(php|[cm]?[jt]sx?|rb|py|dart)$", suite_name):
            nested.append(suite_name)
    label = " > ".join([*nested, name]) if nested else name
    return f"{relative}::{label}" if relative else (f"{classname}::{label}" if classname else label)


def parse_junit_files(files: list[Path], cwd: Path, style: str = "file") -> "RunOutcome":
    """JUnit XML (surefire, gradle, ctest, phpunit, deno, bun, swift xunit, bazel test.xml)."""
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()

    def walk(element: ElementTree.Element, suites: list[ElementTree.Element]) -> None:
        for child in element:
            tag = _local(child.tag)
            if tag == "testsuite":
                walk(child, [*suites, child])
            elif tag == "testcase":
                test_id = junit_case_id(style, child, suites, cwd)
                status, problem = _case_status(child)
                if outcome.statuses.get(test_id) in (FAILED, ERROR) and status == PASSED:
                    continue
                outcome.statuses[test_id] = status
                if status in (FAILED, ERROR):
                    outcome.failures[test_id] = _failure_text(problem, child) or status
                item = test_id.split("::", 1)[0] if "::" in test_id else test_id
                try:
                    outcome.durations[item] = outcome.durations.get(item, 0.0) + float(child.get("time") or 0)
                except ValueError:
                    pass

    for path in files:
        try:
            root = ElementTree.parse(path).getroot()
        except (OSError, ElementTree.ParseError):
            continue
        if _local(root.tag) == "testsuite":
            walk(root, [root])
        else:
            walk(root, [])
    return outcome


TRX_OUTCOMES = {"passed": PASSED, "failed": FAILED, "error": ERROR, "timeout": ERROR, "aborted": ERROR,
                "notexecuted": SKIPPED, "inconclusive": SKIPPED, "notrunnable": SKIPPED, "disconnected": ERROR,
                "passedbutrunaborted": PASSED, "warning": PASSED, "completed": PASSED, "pending": SKIPPED,
                "inprogress": ERROR}


def parse_trx(path: Path) -> "RunOutcome":
    """Visual Studio TRX (dotnet test --logger trx): id = Namespace.Class::Method[(arguments)]."""
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError):
        return outcome
    definitions: dict[str, tuple[str, str]] = {}
    for element in root.iter():
        if _local(element.tag) == "UnitTest":
            method = next((c for c in element.iter() if _local(c.tag) == "TestMethod"), None)
            if method is not None:
                definitions[element.get("id", "")] = (method.get("className", ""), method.get("name", ""))
    for element in root.iter():
        if _local(element.tag) != "UnitTestResult":
            continue
        class_name, method = definitions.get(element.get("testId", ""), ("", ""))
        class_name = class_name.split(",")[0].strip()              # "Ns.Class, Assembly" in older TRX
        test_name = element.get("testName", "") or method
        if class_name and test_name.startswith(class_name + "."):
            test_name = test_name[len(class_name) + 1:]
        test_id = f"{class_name}::{test_name}" if class_name else test_name
        status = TRX_OUTCOMES.get((element.get("outcome") or "").lower(), ERROR)
        outcome.statuses[test_id] = status
        if status in (FAILED, ERROR):
            texts = [c.text or "" for c in element.iter() if _local(c.tag) in ("Message", "StackTrace", "StdErr")]
            outcome.failures[test_id] = "\n".join(t.strip() for t in texts if t.strip())[:MAX_FAILURE_CHARS] or status
        duration = re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", element.get("duration") or "")
        if duration:
            seconds = int(duration.group(1)) * 3600 + int(duration.group(2)) * 60 + float(duration.group(3))
            outcome.durations[class_name or test_id] = outcome.durations.get(class_name or test_id, 0.0) + seconds
    return outcome


CTEST_LINE = re.compile(r"Test\s+#\d+:\s+(\S+)\s+\.+\s*(?:\*+)?(Passed|Failed|Not Run|Exception|Timeout|Disabled|\w+)",
                        re.MULTILINE)


def parse_ctest_text(output: str) -> "RunOutcome":
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    for match in CTEST_LINE.finditer(output):
        name, result = match.groups()
        # "***Skipped" (a SKIP_RETURN_CODE / SKIP_REGULAR_EXPRESSION test) is a skip, not an error (review 2026-10-29)
        status = {"Passed": PASSED, "Failed": FAILED, "Not Run": SKIPPED, "Disabled": SKIPPED,
                  "Skipped": SKIPPED}.get(result, ERROR)
        test_id = f"ctest::{name}"
        outcome.statuses[test_id] = status
        if status in (FAILED, ERROR):
            outcome.failures[test_id] = match.group(0)
    return outcome


def parse_rspec_json(report: Path, cwd: Path) -> "RunOutcome":
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return outcome
    for example in data.get("examples", []):
        file = _relative_file(example.get("file_path") or "", cwd)
        description = example.get("full_description") or example.get("description") or example.get("id") or "?"
        test_id = f"{file}::{description}"
        status = {"passed": PASSED, "failed": FAILED, "pending": SKIPPED}.get(example.get("status"), ERROR)
        outcome.statuses[test_id] = status
        if status in (FAILED, ERROR):
            exception = example.get("exception") or {}
            backtrace = [line for line in exception.get("backtrace") or [] if "/gems/" not in line][:5]
            outcome.failures[test_id] = "\n".join(
                [f"{exception.get('class', '')}: {exception.get('message', '')}".strip(": "), *backtrace,
                 f"{file}:{example.get('line_number', '')}"])[:MAX_FAILURE_CHARS]
        if example.get("run_time") is not None:
            outcome.durations[file] = outcome.durations.get(file, 0.0) + float(example.get("run_time") or 0)
    return outcome


def parse_dart_json(output: str, cwd: Path) -> "RunOutcome":
    """dart test --reporter json / flutter test --machine (one JSON event per line)."""
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    suites: dict[int, str] = {}
    tests: dict[int, dict] = {}
    errors: dict[int, list[str]] = {}
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "suite":
            suite = event.get("suite") or {}
            suites[suite.get("id")] = _relative_file(suite.get("path") or "", cwd)
        elif kind == "testStart":
            test = event.get("test") or {}
            tests[test.get("id")] = test
        elif kind == "error":
            errors.setdefault(event.get("testID"), []).append(
                f"{event.get('error', '')}\n{event.get('stackTrace', '')}".strip())
        elif kind == "testDone":
            test = tests.get(event.get("testID")) or {}
            file = suites.get(test.get("suiteID"), "")
            name = test.get("name") or "?"
            if event.get("hidden"):
                if event.get("result") in ("error", "failure"):
                    test_id = f"{file}::[load]"                     # the file did not compile / load
                    outcome.statuses[test_id] = ERROR
                    outcome.failures[test_id] = "\n".join(errors.get(event.get("testID"), []))[:MAX_FAILURE_CHARS]
                continue
            test_id = f"{file}::{name}" if file else name
            if event.get("skipped"):
                status = SKIPPED
            else:
                status = {"success": PASSED, "failure": FAILED, "error": ERROR}.get(event.get("result"), ERROR)
            outcome.statuses[test_id] = status
            if status in (FAILED, ERROR):
                outcome.failures[test_id] = "\n".join(errors.get(event.get("testID"), []))[:MAX_FAILURE_CHARS] or status
    return outcome


MIX_FAILURE = re.compile(r"^\s+\d+\) ((?:test|doctest|property) .+?) \(([\w.]+)\)\n\s+(\S+?):(\d+)\n(.*?)(?=^\s+\d+\) |"
                         r"^Finished in|^\S|\Z)", re.MULTILINE | re.DOTALL)
MIX_TRACE = re.compile(r"^\s+\* ((?:test|doctest|property) .+?) \((?:[\d.]+m?s|excluded|skipped)\)", re.MULTILINE)
MIX_FILE = re.compile(r"^(\w[\w.]*) \[(\S+\.exs)\]$", re.MULTILINE)


def parse_mix(output: str) -> "RunOutcome":
    """mix test: failures (with their file) always; passing tests only with --trace."""
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    for match in MIX_FAILURE.finditer(output):
        name, _module, file, _line, body = match.groups()
        test_id = f"{file}::{name}"
        outcome.statuses[test_id] = FAILED
        outcome.failures[test_id] = body.strip()[:MAX_FAILURE_CHARS]
    current = ""
    for line in output.splitlines():
        header = MIX_FILE.match(line)
        if header:
            current = header.group(2)
            continue
        trace = MIX_TRACE.match(line)
        if trace and current:
            test_id = f"{current}::{trace.group(1)}"
            outcome.statuses.setdefault(test_id, SKIPPED if "(excluded)" in line or "(skipped)" in line else PASSED)
    return outcome


def parse_julia(output: str) -> "RunOutcome":
    """Julia's Test summaries: one result per innermost @testset (engine/domains/computing/julia/testing.py)."""
    from engine.coding.verification.frameworks import RunOutcome
    from engine.domains.computing.julia.testing import parse_test_output, testset_ids
    outcome = RunOutcome()
    statuses = {"passed": PASSED, "failed": FAILED, "error": ERROR, "skipped": SKIPPED}
    for test_id, status, details in testset_ids(parse_test_output(output)):
        outcome.statuses[test_id] = statuses[status]
        if details:
            outcome.failures[test_id] = details
    return outcome


MINITEST_FAILURE = re.compile(r"^\s*\d+\) (Failure|Error):\n([\w:]+#\S+?)(?: \[(.+?)\])?:\n(.*?)(?=^\s*\d+\) (?:Failure|Error)|"
                              r"^\d+ runs|\Z)", re.MULTILINE | re.DOTALL)
MINITEST_VERBOSE = re.compile(r"^([\w:]+#\S+) = [\d.]+ s = ([.FES])$", re.MULTILINE)


def parse_minitest(output: str) -> "RunOutcome":
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    for match in MINITEST_VERBOSE.finditer(output):
        outcome.statuses[match.group(1)] = {".": PASSED, "F": FAILED, "E": ERROR, "S": SKIPPED}[match.group(2)]
    for match in MINITEST_FAILURE.finditer(output):
        kind, test_id, location, body = match.groups()
        outcome.statuses[test_id] = FAILED if kind == "Failure" else ERROR
        outcome.failures[test_id] = ((f"{location}\n" if location else "") + body.strip())[:MAX_FAILURE_CHARS]
    return outcome


SWIFT_XCTEST = re.compile(r"Test Case '(?:-\[)?([\w.]+?)[ .](\w+)\]?' (passed|failed|skipped)")
SWIFT_TESTING = re.compile(r"^[✔✘↷◇􀟈􀢄]?\s*Test (\w+)\(\)\s+(passed|failed|skipped)", re.MULTILINE)
SWIFT_ERROR = re.compile(r"^(\S+\.swift:\d+): error: ([\w.]+?)[ .:]+(\w+)\s*:\s*(.*)$", re.MULTILINE)


def parse_swift_text(output: str) -> "RunOutcome":
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    for match in SWIFT_XCTEST.finditer(output):
        owner, method, result = match.groups()
        test_id = f"{owner.split('.')[-1]}/{method}"
        outcome.statuses[test_id] = {"passed": PASSED, "failed": FAILED, "skipped": SKIPPED}[result]
    for match in SWIFT_TESTING.finditer(output):
        test_id = f"{match.group(1)}()"
        outcome.statuses.setdefault(test_id, {"passed": PASSED, "failed": FAILED, "skipped": SKIPPED}[match.group(2)])
    for match in SWIFT_ERROR.finditer(output):
        location, owner, method, message = match.groups()
        test_id = f"{owner.split('.')[-1]}/{method}"
        if test_id in outcome.statuses:
            outcome.failures[test_id] = (outcome.failures.get(test_id, "") + f"\n{location}: {message}").strip()[:MAX_FAILURE_CHARS]
    return outcome


BAZEL_LINE = re.compile(r"^(//\S+)\s+(?:\(cached\)\s+)?(PASSED|FAILED TO BUILD|FAILED|FLAKY|TIMEOUT|NO STATUS|SKIPPED|"
                        r"INCOMPLETE)\b", re.MULTILINE)


def parse_bazel(output: str, cwd: Path) -> "RunOutcome":
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    for match in BAZEL_LINE.finditer(output):
        target, result = match.groups()
        status = {"PASSED": PASSED, "FLAKY": PASSED, "FAILED": FAILED, "SKIPPED": SKIPPED, "NO STATUS": SKIPPED}.get(result, ERROR)
        outcome.statuses[target] = status
        if status in (FAILED, ERROR):
            package, _, name = target[2:].partition(":")
            xml = cwd / "bazel-testlogs" / package / name / "test.xml"
            detail = parse_junit_files([xml], cwd, style="class") if xml.is_file() else None
            texts = [f"{i}: {t}" for i, t in (detail.failures.items() if detail else [])]
            outcome.failures[target] = ("\n".join(texts) or f"{target} {result}")[:MAX_FAILURE_CHARS]
    return outcome


def parse_workspace_output(output: str) -> "RunOutcome":
    """Per-package results of the jsworkspace command (markers printed around every package run)."""
    from engine.coding.verification.frameworks import RunOutcome
    outcome = RunOutcome()
    current, lines = "", []
    for line in output.splitlines():
        if line.startswith(PACKAGE_MARK):
            # "<mark> begin <folder>" / "<mark> end <folder> <code>": the folder is everything in between, since a
            # quoted folder name with spaces reaches the output unquoted (echo joins its arguments with one space)
            rest = line[len(PACKAGE_MARK):].lstrip()
            word, _, argument = rest.partition(" ")
            if word == "begin" and argument:
                current, lines = argument, []
            elif word == "end" and " " in argument:
                folder, _, code = argument.rpartition(" ")
                test_id = f"{folder}::test"
                outcome.statuses[test_id] = PASSED if code == "0" else FAILED
                if code != "0":
                    useful = [l for l in lines if re.search(r"(fail|error|assert|expected|✖|✗|×)", l, re.IGNORECASE)]
                    outcome.failures[test_id] = "\n".join(useful[:30] or lines[-25:])[:MAX_FAILURE_CHARS]
                current = ""
            continue
        if current:
            lines.append(line)
    return outcome


MIX_SUMMARY = re.compile(r"^\d+ (?:doctests?|tests?|propert(?:y|ies))\b[^\n]*?\d+ failures?\b[^\n]*$", re.MULTILINE)
MIX_RUN_COUNT = re.compile(r"(\d+) (?:doctests?|tests?|propert(?:y|ies))\b")


def adapter_counts(output: str, framework: str) -> dict[str, int]:
    """Counts printed by runners that do not list every passing test (mix, minitest)."""
    if framework == "mix":
        # "3 tests, 1 failure, 1 skipped" / "2 doctests, 1 property, 5 tests, 0 failures, 2 excluded": every kind of
        # test counts towards the total
        lines = MIX_SUMMARY.findall(output)
        if lines:
            line = lines[-1]
            total = sum(int(number) for number in MIX_RUN_COUNT.findall(line))
            failed = int(re.search(r"(\d+) failures?", line).group(1))
            skipped = sum(int(number) for number in re.findall(r"(\d+) (?:skipped|excluded|invalid)", line))
            return {"passed": max(0, total - failed - skipped), "failed": failed, "skipped": skipped, "errors": 0}
    if framework == "julia":
        from engine.domains.computing.julia.testing import parse_test_output
        result = parse_test_output(output)
        if result.found:
            counts = result.counts
            return {"passed": counts.get("passed", 0), "failed": counts.get("failed", 0),
                    "errors": counts.get("errored", 0), "skipped": counts.get("broken", 0)}
    if framework == "minitest":
        match = re.search(r"(\d+) runs, \d+ assertions, (\d+) failures, (\d+) errors, (\d+) skips", output)
        if match:
            runs, failed, errors, skipped = (int(g) for g in match.groups())
            return {"passed": runs - failed - errors - skipped, "failed": failed, "errors": errors, "skipped": skipped}
    return {}
