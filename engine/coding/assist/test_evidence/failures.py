"""
Legible failures of the node test runner in run_tests, for its two reporters (TAP and spec).

Night trial 2026-12-20 (docs/research/2026-12-22-test-writing.md): node --test prints, for each failing test, a YAML
block with the assertion's message, `expected:`, `actual:` and the test's `location:`. run_tests' generic text summary
(test_runner.summarize_output) kept only the lines with "not ok", "Error" or "assert", so the model read
    not ok 6 - validatePassword - missing requirements (default min 8)
      name: 'AssertionError'
and never the value the code returned. In the recorded trials 34 of the 41 failing node / npm runs had no value, no
message and no location, and the next step was a script or a read to get them back. It was part of agent.test_evidence
(off); a result that hides the reason of a failure is a defect, so node_summary now serves every run.

Each failing test keeps its location, the assertion's message (a diff for deep equality), `expected:`, `actual:` and
`operator:`, without the stack, durations and codes. What the tests printed follows once, bounded: a file that does
not load reports only 'test failed', its reason is in that text. Same format as before ("[n] test name" then the body,
format_summary), so nothing reading the output changes. The values are node's own, nothing is computed.
"""

from __future__ import annotations

import re
from pathlib import Path

TAP_LINE = re.compile(r"^\s*(not ok|ok) \d+ - ", re.MULTILINE)
DROP_KEYS = ("duration_ms", "type", "failureType", "code", "stack")
KEEP_KEYS = ("location", "error", "name", "expected", "actual", "operator")
BODY_CHARS = 700
MAX_VALUE_LINES = 12
# The spec reporter (the default from Node 23, and of a terminal): its last section repeats every failure in full
SPEC_SECTION = re.compile(r"^✖ failing tests:\s*$", re.MULTILINE)
SPEC_WHERE = re.compile(r"^test at (.+)$")
SPEC_TITLE = re.compile(r"^✖ (.+?)(?: \([\d.]+m?s\))?\s*$")
SPEC_COUNT = re.compile(r"^ℹ (pass|fail|cancelled|skipped|todo) (\d+)\s*$", re.MULTILINE)
SPEC_LINE = re.compile(r"^\s*[✖✔▶ℹ﹣] ")
STACK_FRAME = re.compile(r"^\s*at .*(?:\(|\s)(?:file://)?(/?[^()\s]+?):(\d+):\d+\)?")
NODE_INTERNAL = re.compile(r"\bnode:|^\s*(?:at .*)?\(?<anonymous>|^Node\.js v\d|^\s*\^+\s*$")
OBJECT_NOISE = re.compile(r"^\s*(?:generatedMessage|code|diff):|^\s*[{}],?\s*$")
TAP_TOTAL = re.compile(r"^# (?:(?:tests|suites|pass|fail|cancelled|skipped|todo) \d+|duration_ms [\d.]+|Subtest: .*)\s*$")


def is_tap(output: str) -> bool:
    return bool(TAP_LINE.search(output or ""))


def _key(line: str) -> str:
    match = re.match(r"^\s*([A-Za-z_]+):", line)
    return match.group(1) if match else ""


def legible_block(block: str, root: Path | None = None) -> str:
    """The useful part of one failing test's TAP block: location, message, expected, actual, operator."""
    lines = (block or "").splitlines()
    if not lines:
        return ""
    keys = [(index, len(line) - len(line.lstrip()), _key(line)) for index, line in enumerate(lines) if _key(line)]
    base = min((indent for _, indent, _ in keys), default=0)
    kept: list[str] = []
    current, taken = "", 0
    for index, line in enumerate(lines):
        indent = len(line) - len(line.lstrip())
        key = _key(line) if indent <= base else ""
        if key:
            current, taken = key, 0
            if key not in KEEP_KEYS:
                continue
            if key == "location":
                kept.append(f"  at {_where(line.split(':', 1)[1].strip().strip(chr(39) + chr(34)), lines, root)}")
                continue
            if key == "error" and line.rstrip().endswith(("|-", "|", ">-")):
                continue                                   # the message follows, indented
            kept.append("  " + line.strip())
            continue
        if current in KEEP_KEYS and line.strip() and taken < MAX_VALUE_LINES:
            taken += 1
            kept.append("  " + line.rstrip())          # its own indentation: nested values stay readable
    text = "\n".join(kept)
    if not text.strip():                                   # nothing recognised: the old filter's lines
        text = "\n".join(line for line in lines if re.search(r"Error|assert|expected|actual", line, re.IGNORECASE))
    return text[:BODY_CHARS]


def _where(location: str, lines: list[str], root: Path | None) -> str:
    """The failing assertion's line (the first stack frame in the test's file), else the test's own line."""
    file = re.sub(r":\d+:\d+$", "", location)
    shown = location
    for line in lines:
        match = re.search(re.escape(file) + r":(\d+):\d+", line.replace("file://", ""))
        if match and "location:" not in line:
            shown = f"{file}:{match.group(1)} (the test starts at line {location.rsplit(':', 2)[-2]})"
            break
    if root is not None:
        shown = shown.replace(str(root).rstrip("/") + "/", "")
    return shown


def tap_summary(framework: str, code: int, output: str, root: Path):
    """The run's TestSummary from the per-test TAP parser, failures made legible (None: not TAP output)."""
    if not is_tap(output):
        return None
    from engine.coding.strategies.test_runner import summary_from_outcome
    from engine.coding.verification.frameworks.parse import parse_tap

    outcome = parse_tap(output, root)
    if not outcome.statuses:
        return None
    raw = dict(outcome.failures)
    outcome.failures = {test_id: legible_block(_full_block(output, test_id) or text, root)
                        for test_id, text in raw.items()}
    return summary_from_outcome(framework, outcome, code, output)


def spec_summary(framework: str, code: int, output: str, root: Path):
    """The same summary from the spec reporter's "failing tests" section (None: another output, or nothing failed)."""
    section = SPEC_SECTION.search(output or "")
    if section is None:
        return None
    from engine.coding.strategies.test_runner import TestSummary

    counts = {key: int(value) for key, value in SPEC_COUNT.findall(output)}
    failures: list[str] = []
    where, body = "", None
    for line in output[section.end():].splitlines():
        place = SPEC_WHERE.match(line)
        title = SPEC_TITLE.match(line)
        if place:
            where, body = place.group(1).strip(), None
        elif title and where:
            body = [title.group(1), f"  at {where}"]
            failures.append(body)
            where = ""
        elif body is not None:
            body.append(line)
    summary = TestSummary(framework, passed=counts.get("pass", 0), failed=counts.get("fail", 0) or len(failures),
                          errors=counts.get("cancelled", 0), skipped=counts.get("skipped", 0) + counts.get("todo", 0))
    summary.printed = "\n".join(line for line in output[:section.start()].splitlines() if line.strip()
                                and not SPEC_LINE.match(line) and not NODE_INTERNAL.search(line))
    summary.failures = ["\n".join(_spec_block(block, root)) for block in failures]
    return summary if failures else None


def _spec_block(block: list[str], root: Path | None) -> list[str]:
    """Name, location (the assertion's line) and message of one failing test, its values without the object's frame."""
    name, place, body = block[0], block[1], block[2:]
    file = re.sub(r":\d+:\d+$", "", place.strip()[3:])
    kept, size = [], 0
    for line in body:
        frame = STACK_FRAME.match(line)
        if frame:
            if frame.group(1).endswith(file) and "(the test starts" not in place:
                place = f"  at {file}:{frame.group(2)} (the test starts at line {place.rsplit(':', 2)[-2]})"
            continue
        if not line.strip() or NODE_INTERNAL.search(line) or OBJECT_NOISE.match(line):
            continue
        size += len(line) + 1
        if size > BODY_CHARS:
            break
        kept.append("  " + line.rstrip())
    return [name, place, *kept]


def printed(output: str) -> str:
    """What the tests and their files printed in a TAP run (node's comment lines), without its totals and frames."""
    lines = [line[2:].replace("\\#", "#") for line in (output or "").splitlines()
             if line.startswith("# ") and not TAP_TOTAL.match(line)]
    return "\n".join(line for line in lines if line.strip() and not NODE_INTERNAL.search(line))


def node_summary(framework: str, code: int, output: str, root: Path):
    """A node --test run's TestSummary, whatever its reporter (None: another runner's output)."""
    summary = tap_summary(framework, code, output, root)
    if summary is None:
        return spec_summary(framework, code, output, root)
    if not summary.ok:
        summary.printed = printed(output)
    return summary


def _full_block(output: str, test_id: str) -> str:
    """The whole YAML block of a failing test (parse_tap keeps only its first 900 characters, often the stack)."""
    name = test_id.split("::", 1)[-1].split(" > ")[-1]
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if re.match(rf"^\s*not ok \d+ - {re.escape(name)}\s*(#.*)?$", line):
            block = []
            for follow in lines[index + 1:index + 80]:
                if TAP_LINE.match(follow) or re.match(r"^\s*# Subtest:", follow):
                    break
                block.append(follow)
            return "\n".join(block)
    return ""


__all__ = ["is_tap", "legible_block", "node_summary", "printed", "spec_summary", "tap_summary"]
