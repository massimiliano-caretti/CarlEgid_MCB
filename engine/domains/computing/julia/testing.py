"""
Results of Julia tests, computed from what the runner prints (never estimated by the model).

parse_test_output(text)  the Test stdlib output (Pkg.test / include("test/runtests.jl") / TestItemRunner):
                           "Test Summary: | Pass  Fail  Error  Broken  Total  Time" tables -> per-testset counts,
                           "name: Test Failed at file:line" / "Error During Test at file:line" blocks -> failures,
                           "Some tests did not pass: 3 passed, 1 failed, 0 errored, 0 broken." -> totals
coverage_from_cov(files) per-file line coverage from the .cov files Julia writes with --code-coverage
                         (each line: "-" = not executable, a number = times executed)
format_report(result)    the compact text the tool returns
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

MAX_FAILURE_CHARS = 1200
MAX_FAILURES = 30
SUMMARY_HEADER = re.compile(r"^Test Summary:\s*\|(.*)$")
SUMMARY_ROW = re.compile(r"^(\s*)(.*?)\s*\|(.*)$")
FAILURE_HEAD = re.compile(r"^(?:(?P<set>.+?): )?(?P<kind>Test Failed|Error During Test) at (?P<file>.+?):(?P<line>\d+)\s*$")
TOTALS = re.compile(r"Some tests did not pass: (\d+) passed, (\d+) failed, (\d+) errored, (\d+) broken")
COLUMN_KEYS = {"Pass": "passed", "Fail": "failed", "Error": "errored", "Broken": "broken", "Total": "total"}


@dataclass
class TestSet:
    name: str
    depth: int
    passed: int = 0
    failed: int = 0
    errored: int = 0
    broken: int = 0
    total: int = 0
    time: str = ""


@dataclass
class Failure:
    testset: str
    kind: str                     # "failed" | "error"
    file: str
    line: int
    detail: str


@dataclass
class TestResult:
    testsets: list[TestSet] = field(default_factory=list)
    failures: list[Failure] = field(default_factory=list)
    totals: dict[str, int] = field(default_factory=dict)

    @property
    def counts(self) -> dict[str, int]:
        """Totals of the run: the "Some tests did not pass" line, else the top-level rows of the summaries."""
        if self.totals:
            return dict(self.totals)
        top = [t for t in self.testsets if t.depth == 0]
        return {key: sum(getattr(t, key) for t in top) for key in ("passed", "failed", "errored", "broken")}

    @property
    def found(self) -> bool:
        return bool(self.testsets or self.failures or self.totals)

    @property
    def ok(self) -> bool:
        counts = self.counts
        return self.found and not counts.get("failed") and not counts.get("errored") and not self.failures


def _summary_rows(lines: list[str], index: int, header: str) -> tuple[list[TestSet], int]:
    columns = [(m.group(0), m.end()) for m in re.finditer(r"\S+", header)]
    rows = []
    index += 1
    while index < len(lines):
        match = SUMMARY_ROW.match(lines[index])
        if not match or not match.group(2).strip():
            break
        indent, name, values = match.groups()
        testset = TestSet(name.strip(), len(indent) // 2)
        for token in re.finditer(r"\S+", values):
            # values are right-aligned under their column title: the nearest title end is the column
            column = min(columns, key=lambda c: abs(c[1] - token.end())) if columns else None
            if column is None:
                continue
            key = COLUMN_KEYS.get(column[0])
            if key and token.group(0).isdigit():
                setattr(testset, key, int(token.group(0)))
            elif column[0] == "Time":
                testset.time = token.group(0)
        rows.append(testset)
        index += 1
    return rows, index


def _failure_detail(lines: list[str], start: int) -> str:
    detail = []
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.startswith("Stacktrace:") or FAILURE_HEAD.match(line) or SUMMARY_HEADER.match(line):
            break
        if not line.strip() and detail:
            break
        if stripped:
            detail.append(stripped)
    return "\n".join(detail)[:MAX_FAILURE_CHARS]


def parse_test_output(text: str) -> TestResult:
    result = TestResult()
    lines = (text or "").replace("\r\n", "\n").splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        header = SUMMARY_HEADER.match(line)
        if header:
            rows, index = _summary_rows(lines, index, header.group(1))
            result.testsets += rows
            continue
        failure = FAILURE_HEAD.match(line)
        if failure and len(result.failures) < MAX_FAILURES:
            result.failures.append(Failure(
                (failure.group("set") or "").strip(), "failed" if failure.group("kind") == "Test Failed" else "error",
                failure.group("file"), int(failure.group("line")), _failure_detail(lines, index + 1)))
        totals = TOTALS.search(line)
        if totals:
            result.totals = dict(zip(("passed", "failed", "errored", "broken"), (int(g) for g in totals.groups())))
        index += 1
    return result


def format_report(result: TestResult, command: str = "", exit_code: int | None = None) -> str:
    if not result.found:
        status = "no Julia test results found in the output"
        return f"{status}" + (f" (exit code {exit_code})" if exit_code is not None else "")
    counts = result.counts
    head = ("PASSED" if result.ok and exit_code in (0, None) else "FAILED") + ": " + ", ".join(
        f"{counts.get(key, 0)} {key}" for key in ("passed", "failed", "errored", "broken"))
    lines = [head + (f" [{command}]" if command else "")]
    for testset in result.testsets[:40]:
        lines.append(f"{'  ' * testset.depth}- {testset.name}: {testset.passed} passed"
                     + (f", {testset.failed} failed" if testset.failed else "")
                     + (f", {testset.errored} errored" if testset.errored else "")
                     + (f", {testset.broken} broken" if testset.broken else "")
                     + (f" ({testset.time})" if testset.time else ""))
    for failure in result.failures:
        where = f"{failure.file}:{failure.line}"
        lines.append(f"* {failure.kind.upper()} in {failure.testset or 'top level'} at {where}\n"
                     + "\n".join(f"    {line}" for line in failure.detail.splitlines()))
    return "\n".join(lines)


def testset_ids(result: TestResult, test_file: str = "test/runtests.jl") -> list[tuple[str, str, str]]:
    """Per-testset results for the verification: (id, status, failure text), one per innermost testset ("file::Outer/
    Inner"); status passed / failed / error / skipped (only broken tests)."""
    rows: list[tuple[str, str, str]] = []
    path: list[str] = []
    sets = result.testsets
    for index, testset in enumerate(sets):
        path = path[:testset.depth] + [testset.name]
        leaf = index + 1 >= len(sets) or sets[index + 1].depth <= testset.depth
        if not leaf:
            continue
        status = "error" if testset.errored else "failed" if testset.failed else \
            "skipped" if testset.broken and not testset.passed else "passed"
        details = "\n".join(f"{f.file}:{f.line}\n{f.detail}" for f in result.failures if f.testset == testset.name)
        rows.append((f"{test_file}::{'/'.join(path)}", status, details[:MAX_FAILURE_CHARS]))
    return rows


# --------------------------------------------------------------------------- #
# Coverage (.cov files of --code-coverage / Pkg.test(coverage=true))
# --------------------------------------------------------------------------- #

COV_LINE = re.compile(r"^\s*(-|\d+)\s")


def coverage_of_file(text: str) -> tuple[int, int]:
    """(covered lines, executable lines) of one .cov file."""
    covered = total = 0
    for line in text.splitlines():
        match = COV_LINE.match(line[:10] + " ")
        if not match or match.group(1) == "-":
            continue
        total += 1
        covered += int(match.group(1)) > 0
    return covered, total


def source_of_cov(path: Path) -> str:
    """src/foo.jl.12345.cov -> src/foo.jl"""
    return re.sub(r"\.\d+\.cov$|\.cov$", "", str(path))


def coverage_from_cov(files: list[Path], root: Path | None = None) -> dict[str, tuple[int, int]]:
    """{source file: (covered, executable)}: several .cov files of one source (one per process) are merged by taking
    the larger covered count line by line."""
    by_source: dict[str, list[int]] = {}
    for path in files:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        source = source_of_cov(Path(path))
        if root is not None:
            try:
                source = str(Path(source).relative_to(root))
            except ValueError:
                pass
        counts = []
        for line in text.splitlines():
            match = COV_LINE.match(line[:10] + " ")
            counts.append(-1 if not match or match.group(1) == "-" else int(match.group(1)))
        merged = by_source.get(source)
        by_source[source] = counts if merged is None else [max(a, b) for a, b in zip(merged, counts)] \
            + merged[len(counts):] + counts[len(merged):]
    return {source: (sum(1 for c in counts if c > 0), sum(1 for c in counts if c >= 0))
            for source, counts in by_source.items()}


def coverage_report(coverage: dict[str, tuple[int, int]]) -> str:
    if not coverage:
        return "No coverage data (.cov files) was written."
    covered = sum(c for c, _ in coverage.values())
    total = sum(t for _, t in coverage.values())
    lines = [f"Line coverage: {covered}/{total} = {100.0 * covered / total:.1f}%" if total else
             "Line coverage: no executable lines"]
    for source, (c, t) in sorted(coverage.items(), key=lambda item: item[1][0] / item[1][1] if item[1][1] else 1):
        lines.append(f"- {source}: {c}/{t}" + (f" ({100.0 * c / t:.1f}%)" if t else ""))
    return "\n".join(lines[:60])
