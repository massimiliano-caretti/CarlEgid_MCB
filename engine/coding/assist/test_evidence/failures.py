"""
Legible failures of the text-reported test runners in run_tests (agent.test_evidence).

Night trial 2026-12-20 (docs/research/2026-12-22-test-writing.md): node --test prints, for each failing test, a YAML
block with the assertion's message, `expected:`, `actual:` and the test's `location:`. run_tests' generic text summary
(test_runner.summarize_output) kept only the lines with "not ok", "Error" or "assert", so the model read
    not ok 6 - validatePassword - missing requirements (default min 8)
      name: 'AssertionError'
and never the value the code returned (v2/14: 3 wrong expected values; v2/20: 6 failures of its own once/off code,
then a 2,589-token rewrite of the tests instead of a fix of the code). The verification layer already parsed the same
blocks per test (frameworks.parse_tap); go and cargo already went through it in run_tests (_parsed_summary).

With the setting on, a node / npm run whose output is TAP goes through the same per-test parser, and each failing
test keeps: its location, the assertion's message (the `error:` text, a diff for deep equality), `expected:`,
`actual:` and `operator:`, without the stack, durations and codes. Same format as before ("[n] test name" then the
body, format_summary), so nothing reading the output changes. The values are node's own, nothing is computed.
"""

from __future__ import annotations

import re
from pathlib import Path

TAP_LINE = re.compile(r"^\s*(not ok|ok) \d+ - ", re.MULTILINE)
DROP_KEYS = ("duration_ms", "type", "failureType", "code", "stack")
KEEP_KEYS = ("location", "error", "name", "expected", "actual", "operator")
BODY_CHARS = 700
MAX_VALUE_LINES = 12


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
            kept.append("    " + line.strip())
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


__all__ = ["is_tap", "legible_block", "tap_summary"]
