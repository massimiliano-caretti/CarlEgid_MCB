"""
Answers scored by checks that need no judge model, shared by GRPO's rewards (scripts/training/lora_grpo.py, FEAT-11)
and the agents' evaluation (engine/agents/custom/agent_eval.py). The standard library only: the training Python
imports it too. Each check gives a score from 0 to 1; a list of checks gives their mean.

  {"kind": "json", "required": ["name", ...]}       the answer (or its last ```json block) is a JSON object that has
                                                    these keys (0.5 when it is an object without them)
  {"kind": "answer", "expected": "42"}              the final answer (\\boxed{..}, "Answer: ..", else the last line)
                                                    equals it; numbers compared as numbers
  {"kind": "regex", "pattern": "..."}               the pattern is found (Python re, at most 300 characters)
  {"kind": "contains", "all": [...], "none": [...]}  every text of all is in the answer and none of none
  {"kind": "python_tests", "tests": ["assert f(2) == 4", ...]}   the answer's last ```python block (else the whole
                                                    answer) runs, then each test: the share that passes; inside
                                                    bubblewrap without network, a home or a /tmp of the computer,
                                                    with memory, CPU and file-size limits (0 without bwrap)

  checked(spec)   a check validated (ValueError with the reason)       score(checks, text)   their mean score
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

KINDS = ("json", "answer", "regex", "contains", "python_tests")
MAX_PATTERN = 300
MAX_TESTS = 50
TEST_TIMEOUT_S = 10
TEST_MEMORY = 1 << 30                 # bytes of address space for the answer's code
_BOXED = re.compile(r"\\boxed\{([^{}]*)\}")
_ANSWER = re.compile(r"(?im)^\s*(?:final\s+)?answer\s*[:=]\s*(.+?)\s*$")
_FENCE = re.compile(r"```([A-Za-z0-9_+-]*)\s*\n(.*?)```", re.S)
_NUMBER = re.compile(r"^[-+]?(?:\d+(?:,\d{3})*|\d*)(?:\.\d+)?(?:[eE][-+]?\d+)?$")
MARK = "__carlegid_grpo__"


def checked(spec: Any) -> dict:
    if not isinstance(spec, dict) or spec.get("kind") not in KINDS:
        raise ValueError(f"a reward check needs a kind: {', '.join(KINDS)}")
    kind = spec["kind"]
    if kind == "json" and not isinstance(spec.get("required", []), list):
        raise ValueError("json: required is a list of key names")
    if kind == "answer" and not str(spec.get("expected", "")).strip():
        raise ValueError("answer: expected is missing")
    if kind == "regex":
        pattern = str(spec.get("pattern") or "")
        if not pattern or len(pattern) > MAX_PATTERN:
            raise ValueError(f"regex: a pattern of 1 to {MAX_PATTERN} characters")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"regex: {exc}") from None
    if kind == "contains" and not (spec.get("all") or spec.get("none")):
        raise ValueError("contains: all or none lists the texts")
    if kind == "python_tests":
        tests = spec.get("tests")
        tests = [tests] if isinstance(tests, str) else tests
        if not isinstance(tests, list) or not tests or len(tests) > MAX_TESTS or not all(isinstance(t, str) for t in tests):
            raise ValueError(f"python_tests: tests is 1 to {MAX_TESTS} pieces of Python")
        spec = {**spec, "tests": tests}
    return spec


def sandbox_available() -> bool:
    return shutil.which("bwrap") is not None


def final_answer(text: str) -> str:
    boxed = _BOXED.findall(text)
    if boxed:
        return boxed[-1].strip()
    stated = _ANSWER.findall(text)
    if stated:
        return stated[-1].strip()
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _number(text: str) -> float | None:
    cleaned = text.strip().strip("$€%. ").replace(" ", "")
    if not cleaned or not _NUMBER.match(cleaned):
        return None
    try:
        return float(cleaned.replace(",", ""))
    except ValueError:
        return None


def _same_answer(found: str, expected: str) -> bool:
    a, b = _number(found), _number(expected)
    if a is not None and b is not None:
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
    normal = lambda text: re.sub(r"\s+", " ", text.strip().strip(".").lower())   # noqa: E731
    return normal(found) == normal(expected)


def code_of(text: str, languages: tuple[str, ...] = ("python", "py", "")) -> str:
    blocks = [body for language, body in _FENCE.findall(text) if language.lower() in languages]
    return blocks[-1] if blocks else text


def _json_score(text: str, required: list) -> float:
    candidate = code_of(text, ("json", "")).strip()
    try:
        value = json.loads(candidate)
    except ValueError:
        return 0.0
    if not isinstance(value, dict):
        return 0.0
    return 1.0 if all(key in value for key in required) else 0.5


HARNESS = '''
import json, resource, sys
for limit, value in ((resource.RLIMIT_AS, {memory}), (resource.RLIMIT_CPU, {cpu}), (resource.RLIMIT_FSIZE, 1 << 24)):
    resource.setrlimit(limit, (value, value))
code, tests = json.loads(sys.stdin.read())
space = {{"__name__": "__main__"}}
passed = 0
try:
    exec(compile(code, "<answer>", "exec"), space)
    for test in tests:
        try:
            exec(compile(test, "<test>", "exec"), space)
            passed += 1
        except BaseException:
            pass
except BaseException:
    pass
print("{mark}" + json.dumps(passed))
'''


def sandbox_command(python: str = "") -> list[str] | None:
    """bubblewrap around the training Python: no network, an empty home and /tmp, the root read-only."""
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        return None
    prefix = os.path.realpath(sys.prefix)
    python = os.path.realpath(python or sys.executable)          # an environment linked from the home is hidden
    # /run hidden too: a Unix socket there (docker.sock, the buses, /run/user) crosses the network namespace
    return [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run",
            "--tmpfs", os.path.realpath(Path.home()), "--ro-bind", prefix, prefix, "--unshare-all",
            "--die-with-parent", "--new-session", "--chdir", "/tmp", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
            python, "-I", "-c", HARNESS.format(memory=TEST_MEMORY, cpu=TEST_TIMEOUT_S, mark=MARK)]


def run_python_tests(code: str, tests: list[str], command: list[str] | None = None) -> float:
    """The share of the tests that pass after the answer's code (0 when it cannot run)."""
    command = command if command is not None else sandbox_command()
    if command is None:
        return 0.0
    try:
        done = subprocess.run(command, input=json.dumps([code, tests]), capture_output=True, text=True,
                              timeout=TEST_TIMEOUT_S + 5)
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    line = next((row for row in reversed(done.stdout.splitlines()) if row.startswith(MARK)), "")
    try:
        return min(1.0, int(line[len(MARK):]) / max(1, len(tests)))
    except ValueError:
        return 0.0


def score(checks: list[dict], text: str, runner: Callable[[str, list[str]], float] = run_python_tests) -> float:
    """The mean of the checks' scores for one answer."""
    total = 0.0
    for check in checks:
        kind = check["kind"]
        if kind == "json":
            total += _json_score(text, list(check.get("required") or []))
        elif kind == "answer":
            total += float(_same_answer(final_answer(text), str(check["expected"])))
        elif kind == "regex":
            total += float(re.search(check["pattern"], text) is not None)
        elif kind == "contains":
            lowered = text.lower()
            ok = all(str(item).lower() in lowered for item in check.get("all") or []) and \
                not any(str(item).lower() in lowered for item in check.get("none") or [])
            total += float(ok)
        else:
            total += runner(code_of(text), list(check["tests"]))
    return total / max(1, len(checks))


def scores(checks: list[list[dict]], texts: list[str], runner: Callable[[str, list[str]], float] = run_python_tests,
           workers: int = 8) -> list[float]:
    """Every answer scored, the code checks side by side (a subprocess each)."""
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(lambda pair: score(pair[0], pair[1], runner), zip(checks, texts)))


__all__ = ["KINDS", "checked", "code_of", "final_answer", "run_python_tests", "sandbox_available",
           "sandbox_command", "score", "scores"]
