"""
Per-test status read from a test runner's log (pytest -rA, Django's verbose runner, sympy's bin/test), for the SWE-bench
grading of scripts/bench/bench_external.py (split out of it to keep both files short).
"""

from __future__ import annotations

import re

PYTEST_STATUS = re.compile(r"^(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\s+(\S+)", re.MULTILINE)
PYTEST_INLINE = re.compile(r"^(\S+::\S+)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b", re.MULTILINE)
DJANGO_STATUS = re.compile(r"^(\w+) \(([\w.]+)\)(?:\n[^\n]*?)?\s\.\.\.\s*(ok|FAIL|ERROR|skipped|expected failure)",
                           re.MULTILINE)
# Django's verbose runner prints a test with a docstring as its docstring's first line: SWE-bench names such a test by
# that line, so every "<text> ... <verdict>" line is also kept under its text.
DJANGO_LINE = re.compile(r"^(.+?) \.\.\. (ok|FAIL|ERROR|skipped|expected failure)\b", re.MULTILINE)
SYMPY_STATUS = re.compile(r"^(test_\w+)\s+(ok|F|E|f|X|s)\s*$", re.MULTILINE)


def parse_test_log(output: str, repo: str = "") -> dict[str, str]:
    """Per-test status (PASSED / FAILED / ERROR / SKIPPED...) from a pytest -rA, django or sympy log."""
    status: dict[str, str] = {}
    for verdict, test in PYTEST_STATUS.findall(output):
        status[test] = verdict
    for test, verdict in PYTEST_INLINE.findall(output):
        status.setdefault(test, verdict)
    for name, qualified, verdict in DJANGO_STATUS.findall(output):
        mapped = {"ok": "PASSED", "FAIL": "FAILED", "ERROR": "ERROR", "skipped": "SKIPPED",
                  "expected failure": "XFAIL"}[verdict]
        status[f"{name} ({qualified})"] = mapped
        status[f"{name} ({qualified}.{name})"] = mapped              # newer Django names
    if repo == "django/django":
        for text, verdict in DJANGO_LINE.findall(output):
            status.setdefault(text.strip(), {"ok": "PASSED", "FAIL": "FAILED", "ERROR": "ERROR", "skipped": "SKIPPED",
                                             "expected failure": "XFAIL"}[verdict])
    for name, verdict in SYMPY_STATUS.findall(output):
        status[name] = {"ok": "PASSED", "F": "FAILED", "E": "ERROR", "f": "XFAIL", "X": "XPASS", "s": "SKIPPED"}[verdict]
    return status


def _passed(status: dict[str, str], test: str) -> bool:
    verdict = status.get(test)
    if verdict is None and "::" not in test:                        # a bare name: any matching node id
        verdict = next((v for k, v in status.items() if k.endswith(f"::{test}") or k.split(" (")[0] == test), None)
    return verdict in ("PASSED", "XFAIL")
