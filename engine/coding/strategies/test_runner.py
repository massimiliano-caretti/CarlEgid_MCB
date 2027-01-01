"""
Running a project's tests with a compact summary.

It recognizes the kind of project and the test command:
  pytest   (pytest.ini, pyproject with [tool.pytest], conftest.py, test_*.py)  -> results from JUnit XML
  npm      (package.json with a "test" script; in a Python project with pytest tests pytest wins, except for a
           JavaScript / TypeScript target)
  node     (*.test.mjs / *.test.js files)  -> node --test
  go       (go.mod)  -> go test ./...
  cargo    (Cargo.toml)  -> cargo test
  more     Maven, Gradle, .NET, CMake/ctest, make, PHPUnit, RSpec, minitest, Bazel, mix, Swift, Dart/Flutter, Deno,
           Bun, JS workspaces / Nx / Turbo (verification/build_adapters.py: per-test results from their reports)
When nothing can run, the reason says which tools are missing or that the tests are meant to run in a container
(containers are never started).
The model receives: how many tests pass/fail and, for each failure,
test name, location and essential message (not thousands of log lines).
"""

from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.coding.analysis.output_digest import smart_truncate
from engine.coding.analysis.start_errors import own_lines
from engine.coding.strategies import test_projects, test_targets
from engine.core import foreign_dirs

MAX_FAILURES_SHOWN = 8
MAX_FAILURE_CHARS = 900
MAX_PRINTED_CHARS = 1200
MAX_CAPTURED_CHARS = 1800
CAPTURED_LABEL = "Printed by this test:"
TEST_HEADER = re.compile(r"^_{3,} (.+?) _{3,}$")
CAPTURED_HEADER = re.compile(r"^-{3,} Captured (stdout|stderr) \w+ -{3,}$")
RULE_LINE = re.compile(r"^={10,}|^-{10,} |^_{10,}$")
PRINTED_HEADER = "Printed during the run:"
LOCATION_LINE = re.compile(r"\.\w+:\d+")


@dataclass
class TestPlan:
    framework: str
    command: list[str]
    junit_file: Path | None = None
    adapter: Any = None              # build_adapters Framework (None for the built-in plans above)
    report: Path | None = None       # its report / report manifest
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class NoTests:
    """Why plan_tests found nothing to run (missing tools, container-only setup)."""
    reason: str = ""


@dataclass
class TestSummary:
    framework: str
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    failures: list[str] = field(default_factory=list)
    printed: str = ""                # what the failing run printed, when the runner does not say which test did

    @property
    def ok(self) -> bool:
        return self.failed == 0 and self.errors == 0


def project_python(root: Path, default_python: str) -> str:
    """Python of the project's virtual environment, if it exists (otherwise the agent's one)."""
    for name in (".venv", "venv", "env"):
        for candidate in (root / name / "bin" / "python", root / name / "Scripts" / "python.exe"):   # POSIX, Windows
            if candidate.exists():
                return str(candidate)
    return default_python


def has_pytest_tests(root: Path) -> bool:
    if any((root / name).exists() for name in ("pytest.ini", "conftest.py", "tox.ini")):
        return True
    pyproject = root / "pyproject.toml"
    try:
        if pyproject.exists() and "[tool.pytest" in pyproject.read_text(encoding="utf-8", errors="replace"):
            return True
    except OSError:                                      # unreadable: the other signs still count
        pass
    patterns = ("test_*.py", "*_test.py", "tests/test_*.py", "tests/**/test_*.py")
    return any(next(root.glob(pattern), None) for pattern in patterns)


PYTHON_MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "environment.yml",
                    "pytest.ini", "tox.ini", "conftest.py")
JS_TARGET = re.compile(r"\.(?:[cm]?js|jsx|tsx?)(?:$|::|\s)", re.IGNORECASE)


def is_python_project(root: Path) -> bool:
    """A Python manifest or pytest configuration at the root (a stray test_*.py in a JS project is not one)."""
    return any((root / name).exists() for name in PYTHON_MANIFESTS)


def node_test_files(root: Path) -> list[str]:
    """Project-owned test files node runs as they are (dependency, build and hidden folders are never entered)."""

    from engine.coding.workspace.paths import IGNORED_DIRS

    found: list[str] = []
    suffixes = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")
    for folder, subdirs, names in foreign_dirs.walk(root):
        subdirs[:] = sorted(d for d in subdirs if d not in IGNORED_DIRS and not d.startswith("."))
        for name in sorted(names):
            relative = (Path(folder) / name).relative_to(root).as_posix()
            if test_projects.TYPESCRIPT.search(name) and not test_projects.node_reads_typescript():
                continue
            if name.endswith(suffixes) and test_projects.is_js_test(root, relative):
                found.append(relative)
    return found


NO_TESTS_ADVICE = (
    ((".java", ".kt"), "no build file: compile and run them with run_shell (javac, java), or add pom.xml or build.gradle"),
    ((".c", ".cpp", ".cc"), "no build file: compile and run them with run_shell (cc, make), or add a Makefile"),
    ((".js", ".mjs", ".ts"), "add a \"test\" script to package.json or a *.test.js file (node --test)"),
)


def no_tests_advice(root: Path) -> str:
    """What to do in a project with no recognized tests, in its language (tasks 29-30: Java got Python advice)."""
    if test_projects.is_django(root):
        return "a Django project: run its tests with run_shell (python manage.py test)"
    if any(next(root.glob(pattern), None) for pattern in ("*.test.ts", "*.spec.ts", "src/**/*.test.ts", "test*/**/*.ts")):
        return ("the installed node does not run TypeScript: install the project's test runner (vitest, jest, tsx) or "
                "compile the tests with tsc and run the .js files with node --test")
    for suffixes, advice in NO_TESTS_ADVICE:
        patterns = [folder + suffix for suffix in suffixes for folder in ("*", "src/**/*")]
        if any(next(root.glob(pattern), None) for pattern in patterns):
            return advice
    return "create a test file (e.g. test_module.py with pytest) or run the code with run_shell/run_python"


def outside_python_target(root: Path, target: str) -> bool:
    """A target that is a Python file outside the project: an absolute path chat_test_target() made."""
    file = target.partition("::")[0]
    return file.endswith(".py") and Path(file).is_absolute() and not Path(file).is_relative_to(root)


def _pytest_plan(root: Path, target: str, default_python: str, junit_file: Path) -> TestPlan:
    python = project_python(root, default_python)
    # xunit1: the JUnit cases carry their file, so every result has a stable id (verification evidence)
    command = [python, "-m", "pytest", "-q", "--tb=short", "--no-header", "-p", "no:cacheprovider",
               "-o", "junit_family=xunit1", test_targets.KEEP_COLLECTING, f"--junitxml={junit_file}"]
    names = [] if has_pytest_tests(root) else test_projects.python_files_option(root)
    return TestPlan("pytest", command + names + test_targets.arguments("pytest", root, target), junit_file)


def plan_tests(root: Path, target: str, default_python: str, junit_file: Path,
               why: NoTests | None = None) -> TestPlan | None:
    """Test command for the project (None if no tests are recognized; `why` then gets the reason)."""
    from engine.coding.verification import build_adapters as adapters

    def selected(framework: str, script: str = "") -> list[str]:
        return test_targets.arguments(framework, root, target, script)

    if outside_python_target(root, target):              # the chat's own test file: never the project's runner
        return _pytest_plan(root, target, default_python, junit_file)
    detection = adapters.Detection()
    early = adapters.detect_bazel(root, detection) or adapters.detect_adapter_js(root, detection)
    if early is not None:
        return _adapter_plan(early, root, target, junit_file)
    package = root / "package.json"
    # A Python project with pytest tests runs pytest even when its package.json has a test script (front-end
    # tooling, a docs site...): only a JavaScript / TypeScript target still goes to npm there
    python_first = (package.exists() and is_python_project(root) and has_pytest_tests(root)
                    and not JS_TARGET.search(target or ""))
    if package.exists() and not python_first:
        try:
            scripts = json.loads(package.read_text()).get("scripts", {})
        except ValueError:
            scripts = {}
        if "test" in scripts and "no test specified" not in scripts["test"] and shutil.which("npm"):
            if adapters.DOCKER_COMMAND.search(str(scripts["test"])):
                if why is not None:
                    why.reason = adapters.ContainerInfo("package.json test script", str(scripts["test"])).describe()
                return None
            command = ["npm", "test", "--silent", *(["--", *selected("npm", str(scripts["test"]))] if target else [])]
            return TestPlan("npm", _built(command, root, npm=True))
    if has_pytest_tests(root):
        return _pytest_plan(root, target, default_python, junit_file)
    node_tests = node_test_files(root)
    if node_tests:
        return TestPlan("node", _built(["node", "--test", *_node_selection(selected("node"), node_tests)], root))
    if (root / "go.mod").exists() and shutil.which("go"):
        return TestPlan("go", ["go", "test", "-v", *(selected("go") or ["./..."])])     # -v: passing tests are named and counted
    if (root / "go.work").exists() and shutil.which("go"):
        modules = [f"./{m}/..." if m != "." else "./..." for m in adapters.go_work_modules(root)]
        return TestPlan("go", ["go", "test", "-v", *(selected("go") or modules or ["./..."])])
    if (root / "Cargo.toml").exists() and shutil.which("cargo"):
        return TestPlan("cargo", ["cargo", "test", "--no-fail-fast", *selected("cargo")])
    late = adapters.detect_late(root, detection)
    container = adapters.detect_container(root)
    if late is not None and not (late.name == "make" and container is not None
                                 and adapters.DOCKER_COMMAND.search(container.command or "")):
        return _adapter_plan(late, root, target, junit_file)
    if late is None and not test_projects.subprojects(root) and not test_projects.is_django(root) and test_projects.nested_python_tests(root):
        return _pytest_plan(root, target, default_python, junit_file)
    for name, tool in (("go.mod", "go"), ("Cargo.toml", "cargo")):
        if (root / name).exists() and not shutil.which(tool):
            detection.missing.append(f"{name} project: {tool} is not installed")
    detection.container = container
    if why is not None:
        why.reason = detection.explain()
    return None


def _built(command: list[str], root: Path, npm: bool = False) -> list[str]:
    """The command after the build its tests need (build_first.py: tests that import the compiled TypeScript)."""
    if not (root / "tsconfig.json").is_file():
        return command
    from engine.coding.strategies.build_first import npm_test_builds, with_build
    return command if npm and npm_test_builds(root) else with_build(command, root, node_test_files(root))


def _node_selection(chosen: list[str], files: list[str]) -> list[str]:
    """A bare name filter needs the files to look in."""
    return chosen + files if not chosen or all(argument.startswith("--") for argument in chosen) else chosen


def target_selection(root: Path, framework, target: str) -> tuple[list[str], list[str], list[str]]:
    """(files, packages, test ids / name filters) of a run_tests target for an adapter framework."""
    from engine.coding.verification import build_adapters as adapters

    target = target.strip()
    if not target:
        return [], [], []
    path = (root / target)
    try:
        exists = path.exists() and path.resolve().is_relative_to(root.resolve())
    except OSError:
        exists = False
    if not exists:
        return [], [], [target]
    relative = path.resolve().relative_to(root.resolve()).as_posix()
    name = framework.name
    if name == "jsworkspace":
        owner = adapters.package_of(relative if path.is_file() else relative + "/x", framework.packages)
        return [], [owner] if owner else [], []
    if name == "dotnet" and relative.endswith(("proj", ".sln")):
        return [], [relative], []
    if path.is_dir():
        if name == "bazel":
            return [], ["//..." if relative == "." else f"//{relative}/..."], []
        if name in ("maven", "gradle") and relative != "." and any(
                (path / m).is_file() for m in ("pom.xml", "build.gradle", "build.gradle.kts")):
            return [], [relative], []
        if relative == ".":
            return [], [], []
    return [relative], [], []


def _adapter_plan(framework, root: Path, target: str, junit_file: Path) -> TestPlan | None:
    from engine.coding.verification.frameworks import NO_COLOR_ENV, plan_run

    artifacts = junit_file.parent / "test_artifacts"
    if junit_file.parent.resolve() == root.resolve() or root.resolve() in junit_file.parent.resolve().parents:
        # a probe (project profile, code verifier): never create report folders inside the user's project
        import hashlib
        import tempfile
        digest = hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:12]
        artifacts = Path(tempfile.gettempdir()) / "carlegid-test-artifacts" / digest
    files, packages, test_ids = target_selection(root, framework, target)
    planned = plan_run(framework, root, artifacts, files=files, packages=packages, test_ids=test_ids)
    if planned is None and (files or packages or test_ids):
        planned = plan_run(framework, root, artifacts)                 # cannot select: the whole suite
    if planned is None:
        return None
    return TestPlan(framework.name, planned.command, None, adapter=framework, report=planned.report_file,
                    env={**NO_COLOR_ENV, **planned.env})


def summary_from_outcome(framework: str, outcome, code: int, output: str) -> TestSummary:
    """Summary of an adapter run from its per-test results (counts printed by the runner when it lists only failures)."""
    summary = TestSummary(framework)
    statuses = list(outcome.statuses.values())
    summary.passed, summary.failed = statuses.count("passed"), statuses.count("failed")
    summary.errors, summary.skipped = statuses.count("error"), statuses.count("skipped")
    counts = getattr(outcome, "counts", {}) or {}
    for key in ("passed", "failed", "errors", "skipped"):
        if counts.get(key, 0) > getattr(summary, key):
            setattr(summary, key, counts[key])
    for test_id, status in outcome.statuses.items():
        if status in ("failed", "error"):
            summary.failures.append(f"{test_id}\n{(outcome.failures.get(test_id) or '').strip()[:MAX_FAILURE_CHARS]}".strip())
    if code != 0 and summary.ok:
        summary.errors = max(1, summary.errors)
        summary.failures.append(output[-MAX_FAILURE_CHARS * 2:])
    return summary


def summarize_junit(path: Path, cwd: Path = Path(".")) -> TestSummary | None:
    """Summary from pytest's JUnit XML results."""
    from engine.coding.verification.frameworks.parse import pytest_id

    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError):
        return None
    summary = TestSummary("pytest")
    for case in root.iter("testcase"):
        name = pytest_id(case, cwd)                                # file::test, a valid target for the next run
        problem = case.find("failure") if case.find("failure") is not None else case.find("error")
        if case.find("skipped") is not None:
            summary.skipped += 1
        elif problem is not None:
            if problem.tag == "failure":
                summary.failed += 1
            else:
                summary.errors += 1
            details = (problem.get("message") or "") + "\n" + (problem.text or "")
            summary.failures.append(f"{name}\n{_essential(details)}")
        else:
            summary.passed += 1
    return summary


def captured_output(output: str) -> dict[str, str]:
    """pytest's "Captured stdout / stderr" of each failing test, by the name in its header ("TestCart.test_total")."""
    found: dict[str, str] = {}
    name, kind, text = "", "", []
    for line in [*(output or "").splitlines(), "=" * 12]:
        header, section = TEST_HEADER.match(line), CAPTURED_HEADER.match(line)
        if header or section or RULE_LINE.match(line):
            if name and kind and "\n".join(text).strip():
                found[name] = "\n".join([*([found[name]] if name in found else []), *text]).strip("\n")
            kind, text = (section.group(1) if section else ""), []
            name = header.group(1) if header else name if section else ""
        elif kind:
            text.append(line)
    return found


def add_captured(summary: TestSummary, output: str) -> None:
    """
    What each failing test printed, under its failure (bounded). The model puts prints in the code to see its values:
    in seven recorded runs run_tests dropped them, and v2/03 spent 110 s on scripts because "my DEBUG prints are not
    appearing" (2026-12-24).
    """
    captured, left = captured_output(output), MAX_CAPTURED_CHARS
    for index, failure in enumerate(summary.failures):
        name = failure.split("\n", 1)[0].partition("::")[2].replace("::", ".")
        text = captured.get(name, "")
        if text and left > 0:
            shown = smart_truncate(text, min(left, MAX_FAILURE_CHARS))
            left -= len(shown)
            summary.failures[index] = f"{failure}\n{CAPTURED_LABEL}\n{shown}"


def _essential(details: str) -> str:
    """The useful lines of a failure: assertion, 'E' lines, location in the code."""
    lines = [line for line in details.splitlines() if line.strip()]
    useful = [line for line in lines if line.lstrip().startswith(("E ", ">")) or re.search(r"\.py:\d+", line)
              or "Error" in line or "assert" in line]
    unique, seen = [], set()
    for line in own_lines(useful or lines[-12:]):             # JUnit's message, then the same text as an "E" line
        key = re.sub(r"^\s*E\s+", "", line).strip()
        if key not in seen:
            seen.add(key)
            unique.append(line)
    return "\n".join(unique)[:MAX_FAILURE_CHARS]


def summarize_output(framework: str, code: int, output: str) -> TestSummary:
    """Approximate summary from the text output (frameworks other than pytest)."""
    summary = TestSummary(framework)
    counts = {
        "passed": r"(?:# pass|passing|passed|ok)\D{0,3}(\d+)|(\d+) (?:passing|passed)",
        "failed": r"(?:# fail|failing|failed)\D{0,3}(\d+)|(\d+) (?:failing|failed)",
    }
    # node --test summary lines ("# pass 5" in TAP, "ℹ pass 5" in the spec reporter): the per-test "ok 1 - name"
    # lines come first and would otherwise be read as the count
    totals = {"passed": r"^(?:#|ℹ) pass (\d+)\s*$", "failed": r"^(?:#|ℹ) fail (\d+)\s*$"}
    for key, pattern in counts.items():
        match = re.search(totals[key], output, re.MULTILINE) or re.search(pattern, output, re.IGNORECASE)
        if match:
            setattr(summary, key, int(next(g for g in match.groups() if g)))
    if code != 0 and summary.failed == 0:
        summary.errors = 1
    if code != 0:
        summary.failures.append(_failure_text(output))
    return summary


FAILURE_LINE = re.compile(r"not ok|FAIL|✖|●|✕|Error|assert")
# What a jest, vitest or mocha failure says besides its title: the two values, the diff and the place
VALUE_LINE = re.compile(r"^\s*(?:[-+] |at \S|❯ )|\b(?:expected|received|actual)\b", re.IGNORECASE)


def _failure_text(output: str) -> str:
    """The output from its first failure on when it is short, else its failure lines with their values."""
    limit = MAX_FAILURE_CHARS * 3
    lines = output.splitlines()
    first = next((index for index, line in enumerate(lines) if FAILURE_LINE.search(line)), None)
    if first is None:
        return output[-MAX_FAILURE_CHARS:]
    text = "\n".join(lines[first:])
    if len(text) <= limit:
        return text
    kept = [line for line in lines[first:] if FAILURE_LINE.search(line)
            or (VALUE_LINE.search(line) and "node_modules" not in line and "node:" not in line)]
    return "\n".join(kept)[:limit]


def _same_error_key(failure: str) -> tuple[str, ...]:
    """What makes two failures the same error: their message lines, without the name and the code locations."""
    return tuple(line.strip() for line in failure.split(f"\n{CAPTURED_LABEL}\n", 1)[0].splitlines()[1:]
                 if line.strip() and not line.lstrip().startswith(">") and not LOCATION_LINE.search(line))


def grouped_failures(failures: list[str]) -> list[list[str]]:
    """The failures in order, those with one error together (task 05: 8 failures, 7 of them one TypeError)."""
    groups: dict[object, list[str]] = {}
    for failure in failures:
        key = _same_error_key(failure) or object()
        groups.setdefault(key, []).append(failure)
    return list(groups.values())


NO_TESTS_RAN = re.compile(r"\bno tests ran\b|\bcollected 0 items\b|\bno tests? (?:found|collected)\b", re.IGNORECASE)
NO_TESTS_FOUND = ("Write the tests first (files tests/test_*.py with functions test_*), then run run_tests again; "
                  "a test file that does not import shows up as an error, not as this.")


def format_summary(summary: TestSummary) -> str:
    """Counts, then each failure: one error shown once under all its test names (evidence_port.py reads "[n] name")."""
    if not (summary.passed or summary.failed or summary.skipped) and summary.errors <= 1 and \
            NO_TESTS_RAN.search("\n".join(summary.failures)):
        # A project with no test yet read "THERE ARE FAILURES - 1 errors ... the first failing test is no:" (pytest's
        # "no tests ran" taken for a failure)
        return f"Tests ({summary.framework}): NO TESTS FOUND - nothing was collected, no test ran. " + NO_TESTS_FOUND
    status = "ALL PASSED" if summary.ok else "THERE ARE FAILURES"
    header = (f"Tests ({summary.framework}): {status} - {summary.passed} passed, {summary.failed} failed, "
              f"{summary.errors} errors, {summary.skipped} skipped")
    if summary.ok:
        return header
    groups = grouped_failures(summary.failures)
    shown, number, parts = groups[:MAX_FAILURES_SHOWN], 0, []
    for group in shown:
        names = []
        for failure in group:
            number += 1
            names.append(f"[{number}] {failure.splitlines()[0] if failure.strip() else ''}")
        body = "\n".join(group[0].splitlines()[1:])
        parts.append("\n".join([*names, *([body] if body else [])]))
    left = len(summary.failures) - sum(len(group) for group in shown)
    text = header + "\n\n" + "\n\n".join(parts) + (f"\n... and {left} more failures" if left else "")
    if summary.printed.strip():
        text += f"\n\n{PRINTED_HEADER}\n{smart_truncate(summary.printed.strip(), MAX_PRINTED_CHARS)}"
    return text
