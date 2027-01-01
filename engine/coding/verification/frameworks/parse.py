"""Outcomes parsed from JUnit, unittest, TAP, Jest, go test and cargo output."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from engine.coding.verification import build_adapters as adapters

from engine.coding.verification.frameworks.common import (
    CARGO_DOCTESTS,
    CARGO_RUNNING,
    CARGO_TEST,
    ERROR,
    FAILED,
    JS_TEST_FILE,
    MAX_FAILURE_CHARS,
    PASSED,
    RunOutcome,
    SKIPPED,
    TAP_RESULT,
    TAP_SUBTEST,
    UNITTEST_LINE,
)
from engine.coding.verification.opaque_failures import failing_lines
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.frameworks.common import Framework

GO_STARTED = re.compile(r"^=== (?:RUN|CONT|NAME)\s+(\S+)")
GO_RESULT = re.compile(r"^\s*--- (PASS|FAIL|SKIP): (\S+)")
GO_PACKAGE_END = re.compile(r"^(?:FAIL|ok|PASS|=== PAUSE|exit status)\b")
# "ok  \texample.com/a\t0.01s", "FAIL\texample.com/b [build failed]": closes the results printed since the last one
GO_PACKAGE = re.compile(r"^(?:ok|FAIL|---|\?)\s+(?P<package>\S+)\s+(?P<rest>[\d.]+s\b|\(cached\)|\[.*)")
GO_BUILD_HEADER = re.compile(r"^# (\S+)")
GO_FRAME_PLACE = re.compile(r"^(/\S+\.go):(\d+)(?: \+0x[0-9a-f]+)?$")
GO_STACK = re.compile(r"^(?:goroutine \d+ \[|created by |exit status |\[signal )")


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #

def parse_outcome(framework: Framework, code: int, output: str, report: Path | None, cwd: Path,
                  command_label: str = "") -> RunOutcome:
    """Per-test results of a run (generic commands: one pseudo-test named after the command)."""
    name = framework.name
    outcome = RunOutcome()
    if name == "pytest" and report is not None:
        outcome = parse_junit(report, cwd)
    elif name == "unittest":
        outcome = parse_unittest(output)
    elif name == "node":
        outcome = parse_tap(output, cwd)
    elif name in ("jest", "vitest") and report is not None:
        outcome = parse_jest_json(report, cwd)
    elif name == "go":
        outcome = parse_go_json(output, framework.go_module, framework.extra.get("go_modules"))
    elif name == "cargo":
        outcome = parse_cargo(output)
    elif name in adapters.ADAPTER_FRAMEWORKS:
        outcome = adapters.parse_adapter(framework, code, output, report, cwd)
        outcome.counts.update(adapters.adapter_counts(output, name))
    if not outcome.statuses and not framework.per_test_ids:
        label = command_label or ("npm test" if name == "npm" else framework.command if name == "make"
                                  else name if name in adapters.ADAPTER_FRAMEWORKS else f"command::{framework.command}")
        outcome.statuses[label] = PASSED if code == 0 else FAILED
        if code != 0:
            outcome.failures[label] = output[-MAX_FAILURE_CHARS:]
            outcome.failing_lines[label] = failing_lines(output, code)
    elif (code != 0 and not (name == "pytest" and code == 5)
          and not outcome.ids(FAILED) and not outcome.ids(ERROR)):
        # the run broke before reporting (collection/compile error, crash, timeout)
        label = f"[run]::{name}"
        outcome.statuses[label] = ERROR
        outcome.failures[label] = output[-MAX_FAILURE_CHARS * 2:]
        outcome.failing_lines[label] = failing_lines(output, code)
    return outcome


def _essential(text: str) -> str:
    lines = [line for line in (text or "").splitlines() if line.strip()]
    useful = [line for line in lines if line.lstrip().startswith(("E ", ">")) or re.search(r"\.py:\d+", line)
              or "Error" in line or "assert" in line]
    return "\n".join(useful or lines[-12:])[:MAX_FAILURE_CHARS]


def pytest_id(case: ElementTree.Element, cwd: Path) -> str:
    name = case.get("name", "")
    classname = case.get("classname") or ""
    file = (case.get("file") or "").replace("\\", "/")
    if file:
        module = file[:-3].replace("/", ".") if file.endswith(".py") else file
        rest = classname[len(module) + 1:] if classname.startswith(module + ".") else ""
        return "::".join([file, *[p for p in rest.split(".") if p], name])
    parts = classname.split(".") if classname else []
    for cut in range(len(parts), 0, -1):                 # longest prefix that is a file of the project
        candidate = "/".join(parts[:cut]) + ".py"
        if (cwd / candidate).is_file():
            return "::".join([candidate, *parts[cut:], name])
    return "::".join([*([classname] if classname else []), name])


def parse_junit(report: Path, cwd: Path) -> RunOutcome:
    outcome = RunOutcome()
    try:
        root = ElementTree.parse(report).getroot()
    except (OSError, ElementTree.ParseError):
        return outcome
    for case in root.iter("testcase"):
        test_id = pytest_id(case, cwd)
        failure, error = case.find("failure"), case.find("error")
        if case.find("skipped") is not None:
            status = SKIPPED
        elif failure is not None:
            status = FAILED
        elif error is not None:
            status = ERROR
        else:
            status = PASSED
        if outcome.statuses.get(test_id) in (FAILED, ERROR):
            continue                                       # error in teardown after a failure: keep the failure
        outcome.statuses[test_id] = status
        problem = failure if failure is not None else error
        if problem is not None:
            outcome.failures[test_id] = _essential((problem.get("message") or "") + "\n" + (problem.text or ""))
        file = test_id.split("::", 1)[0]
        try:
            outcome.durations[file] = outcome.durations.get(file, 0.0) + float(case.get("time") or 0)
        except ValueError:
            pass
    return outcome


def parse_unittest(output: str) -> RunOutcome:
    outcome = RunOutcome()
    for match in UNITTEST_LINE.finditer(output):
        name, inner, status = match.groups()
        test_id = inner if inner.endswith("." + name) else f"{inner}.{name}"
        outcome.statuses[test_id] = {"ok": PASSED, "FAIL": FAILED, "ERROR": ERROR, "expected failure": PASSED,
                                     "unexpected success": FAILED}.get(status, SKIPPED)
    for block in re.finditer(r"^(?:FAIL|ERROR): (\w+) \(([\w.]+)\)\n-+\n(.*?)(?=^={10,}|^-{10,}\nRan |\Z)", output,
                             re.MULTILINE | re.DOTALL):
        name, inner, text = block.groups()
        test_id = inner if inner.endswith("." + name) else f"{inner}.{name}"
        outcome.failures[test_id] = _essential(text)
    return outcome


# A TAP block names the values (expected, actual) last, after the timing and the stack: cut at MAX_FAILURE_CHARS it lost
# them. The text shown to the model is the legible part of it (classification.failure_details)
TAP_BLOCK_LINES = 80
TAP_BLOCK_CHARS = 4000


def parse_tap(output: str, cwd: Path) -> RunOutcome:
    """node --test TAP: nested subtests become 'suite > test'; a top level named after a test file gives the file."""
    outcome = RunOutcome()
    results: list[tuple[int, list[str], str, int]] = []      # (depth, path, status, line index)
    stack: list[str] = []
    lines = output.splitlines()
    for index, line in enumerate(lines):
        subtest = TAP_SUBTEST.match(line)
        if subtest:
            depth = len(subtest.group(1)) // 4
            stack = stack[:depth] + [subtest.group(2).strip()]
            continue
        result = TAP_RESULT.match(line)
        if not result:
            continue
        depth = len(result.group(1)) // 4
        path = stack[:depth] + [result.group(3).strip()]
        status = SKIPPED if result.group(4) else (PASSED if result.group(2).lower() == "ok" else FAILED)
        results.append((depth, path, status, index))
    for position, (depth, path, status, index) in enumerate(results):
        if position > 0 and results[position - 1][0] > depth:
            continue                                         # a suite/file whose children were reported
        file = ""
        if path and JS_TEST_FILE.search(path[0]):
            first = Path(path[0])
            try:
                file = (first.relative_to(cwd) if first.is_absolute() else first).as_posix()
            except ValueError:
                file = first.as_posix()
            path = path[1:] or path
        test_id = (f"{file}::" if file else "") + " > ".join(path)
        outcome.statuses[test_id] = status
        if status == FAILED:
            block = []
            for line in lines[index + 1:index + TAP_BLOCK_LINES]:
                if TAP_RESULT.match(line) or TAP_SUBTEST.match(line):
                    break
                block.append(line)
            outcome.failures[test_id] = "\n".join(block).strip()[:TAP_BLOCK_CHARS]
    return outcome


def parse_jest_json(report: Path, cwd: Path) -> RunOutcome:
    outcome = RunOutcome()
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return outcome
    for suite in data.get("testResults", []):
        file = Path(suite.get("name") or suite.get("testFilePath") or "")
        try:
            relative = file.relative_to(cwd).as_posix() if file.is_absolute() else file.as_posix()
        except ValueError:
            relative = file.as_posix()
        assertions = suite.get("assertionResults") or []
        for item in assertions:
            full = item.get("fullName") or " ".join([*(item.get("ancestorTitles") or []), item.get("title", "")]).strip()
            test_id = f"{relative}::{full}"
            status = {"passed": PASSED, "failed": FAILED, "pending": SKIPPED, "skipped": SKIPPED, "todo": SKIPPED,
                      "disabled": SKIPPED}.get(item.get("status"), ERROR)
            outcome.statuses[test_id] = status
            if status == FAILED:
                outcome.failures[test_id] = "\n".join(item.get("failureMessages") or [])[:MAX_FAILURE_CHARS]
        if not assertions and suite.get("status") == "failed":
            test_id = f"{relative}::[suite]"
            outcome.statuses[test_id] = ERROR
            outcome.failures[test_id] = str(suite.get("message") or "")[:MAX_FAILURE_CHARS]
        start, end = suite.get("startTime"), suite.get("endTime")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
            outcome.durations[relative] = (end - start) / 1000
    return outcome


def go_package_dir(package: str, module: str, modules: dict[str, str] | None = None) -> str:
    if module and package == module:
        return "."
    if module and package.startswith(module + "/"):
        return "./" + package[len(module) + 1:]
    for path, directory in sorted((modules or {}).items(), key=lambda item: -len(item[0])):     # go.work modules
        if package == path or package.startswith(path + "/"):
            rest = package[len(path):].lstrip("/")
            return "./" + "/".join(p for p in (directory if directory != "." else "", rest) if p) if (rest or directory != ".") else "."
    return package


def parse_go_json(output: str, module: str, modules: dict[str, str] | None = None) -> RunOutcome:
    outcome = RunOutcome()
    texts: dict[str, list[str]] = {}
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        action = event.get("Action")
        if action == "build-output":                         # Go >= 1.24: compile errors (review 2026-10-29)
            built = go_package_dir(str(event.get("ImportPath") or "").split(" ")[0], module, modules)
            texts.setdefault(f"{built}::[build]", []).append(event.get("Output", ""))
            continue
        package = go_package_dir(event.get("Package", ""), module, modules)
        test = event.get("Test") or ""
        key = f"{package}::{test}" if test else f"{package}::[package]"
        if action == "output":
            texts.setdefault(key, []).append(event.get("Output", ""))
            continue
        if action not in ("pass", "fail", "skip"):
            continue
        if not test:
            if action == "pass" and event.get("Elapsed") is not None:
                outcome.durations[package] = float(event["Elapsed"])
            elif action == "fail" and not any(k.startswith(package + "::") for k in outcome.statuses):
                outcome.statuses[key] = ERROR                # build failure: no test of the package ran
                failed_build = go_package_dir(str(event.get("FailedBuild") or ""), module, modules) or package
                build = texts.get(f"{failed_build}::[build]") or texts.get(f"{package}::[build]") or []
                outcome.failures[key] = "".join([*build, *texts.get(key, [])])[-MAX_FAILURE_CHARS:]
            continue
        if "/" in test:
            continue                                         # subtests: the parent test carries the outcome
        outcome.statuses[key] = {"pass": PASSED, "fail": FAILED, "skip": SKIPPED}[action]
        if action == "fail":
            outcome.failures[key] = "".join(texts.get(key, []))[-MAX_FAILURE_CHARS:]
    return outcome


def parse_cargo(output: str) -> RunOutcome:
    outcome = RunOutcome()
    crate = ""
    for line in output.splitlines():
        running = CARGO_RUNNING.match(line)
        if running:
            crate = running.group(1)
            continue
        doc = CARGO_DOCTESTS.match(line)
        if doc:
            crate = f"{doc.group(1)}(doc)"
            continue
        result = CARGO_TEST.match(line)
        if result:
            test_id = f"{crate or 'crate'}::{result.group(1)}"
            outcome.statuses[test_id] = {"ok": PASSED, "FAILED": FAILED, "ignored": SKIPPED}[result.group(2)]
    for block in re.finditer(r"^---- (\S.*?) stdout ----\n(.*?)(?=^---- |^failures:|\Z)", output, re.MULTILINE | re.DOTALL):
        for test_id in outcome.statuses:
            if test_id.endswith("::" + block.group(1)):
                outcome.failures[test_id] = block.group(2).strip()[:MAX_FAILURE_CHARS]
    return outcome


def parse_go_text(output: str, module: str = "", modules: dict[str, str] | None = None, root: Path | None = None) -> RunOutcome:
    """
    `go test -v` text. A test's log lines come after "=== RUN" (with -v) or after its "--- FAIL" line (without), so a
    failure keeps them either way: the `want` lines are the diagnosis. Subtests count in their parent, as in the JSON,
    and are named in its lines. Each package's results end with its "ok" / "FAIL" line: the ids are the JSON's, so two
    packages with one test name stay apart and a test that failed before the turn is recognised.
    """
    outcome = RunOutcome()
    statuses: dict[str, str] = {}
    texts: dict[str, list[str]] = {}
    built: dict[str, list[str]] = {}
    current = building = ""

    def close(package: str) -> None:
        for name, status in statuses.items():
            outcome.statuses[f"{package}::{name}"] = status
            if status == FAILED:
                text = "\n".join(_go_own_frames(texts.get(name, []), root))
                outcome.failures[f"{package}::{name}"] = text[:MAX_FAILURE_CHARS]
        statuses.clear()
        texts.clear()

    for line in output.splitlines():
        started, result, package = GO_STARTED.match(line), GO_RESULT.match(line), GO_PACKAGE.match(line)
        header = GO_BUILD_HEADER.match(line)
        if started or result or package:
            building = ""
        if header:
            building = go_package_dir(header.group(1), module, modules)
        elif started:
            current = started.group(1)
        elif result:
            current = result.group(2)
            if "/" not in current:
                statuses[current] = {"PASS": PASSED, "FAIL": FAILED, "SKIP": SKIPPED}[result.group(1)]
        elif package:
            name = go_package_dir(package["package"], module, modules)
            if line.startswith("FAIL") and not statuses:     # it does not build, or it stopped before any result
                outcome.statuses[f"{name}::[package]"] = ERROR
                reason = "\n".join(built.get(name) or [line.replace("\t", " ")])
                outcome.failures[f"{name}::[package]"] = reason[:MAX_FAILURE_CHARS]
            close(name)
            current = ""
        elif GO_PACKAGE_END.match(line):
            current = ""
        elif building and line.strip():
            built.setdefault(building, []).append(line)
        elif current and line.strip():
            parent, _, subtest = current.partition("/")
            kept = texts.setdefault(parent, [])
            if subtest and f"in {parent}/{subtest}:" not in kept:
                kept.append(f"in {parent}/{subtest}:")
            kept.append(line.strip())
    close("?")
    return outcome


def _go_own_frames(lines: list[str], root: Path | None) -> list[str]:
    """A panic's stack reduced to the frames of the project (each frame: the function, then its file and line)."""
    if root is None or not any(GO_FRAME_PLACE.match(line) for line in lines):
        return lines
    inside = str(root.resolve()).rstrip("/") + "/"
    kept: list[str] = []
    for line in lines:
        place = GO_FRAME_PLACE.match(line)
        if place:
            function = kept.pop() if kept else ""
            if place.group(1).startswith(inside):
                kept.append(f"{place.group(1)[len(inside):]}:{place.group(2)} {function}")
        elif not GO_STACK.match(line):
            kept.append(line)
    return kept


def _go_modules(root: Path) -> tuple[str, dict[str, str] | None]:
    try:
        match = re.search(r"^module\s+(\S+)", (root / "go.mod").read_text(errors="replace"), re.MULTILINE)
    except OSError:
        match = None
    directories = adapters.go_work_modules(root)
    return match.group(1) if match else "", adapters.go_module_paths(root, directories) if directories else None


def tool_outcome(framework: str, code: int, output: str, junit: Path | None, cwd: Path) -> RunOutcome:
    """Per-test results of a run made by the run_tests tool (its own command, default reporters)."""
    if framework == "pytest" and junit is not None:
        return parse_junit(junit, cwd)
    if framework in ("node", "npm"):                       # npm: per-test ids when its script runs node --test
        return parse_tap(output, cwd)
    if framework == "go":
        return parse_go_text(output, *_go_modules(cwd), cwd)
    if framework == "cargo":
        return parse_cargo(output)
    return RunOutcome()
