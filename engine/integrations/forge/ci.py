"""
CI results made readable for the agent, and the bound on fix rounds.

  summarize_log(log)        failing job / step / the relevant lines (errors with a little context), trimmed
  map_locations(lines,repo) the files and tests of the repository the lines point to (pytest ids, tracebacks,
                            path:line, jest FAIL lines, go test names), CI checkout prefixes removed
  CiRounds                  per chat + repository + branch: the head commits whose CI failed. After
                            max_ci_rounds failing heads the loop stops (no more fix-and-push): the agent reports.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

TIMESTAMP = re.compile(r"^﻿?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?")
GITLAB_SECTION = re.compile(r"section_(?:start|end):\d+:[\w.-]+(?:\[[^\]]*\])?")
NOISE = re.compile(r"^(##\[(?:group|endgroup)\]|::(?:group|endgroup)::|shell: |env:|\s*$)")
ERROR_LINE = re.compile(
    r"(\berror\b|\berrors?:|\bfail(ed|ure|ing)?\b|FAILED|\bassert|Traceback|Exception\b|\bpanic:|✕|✗|●|"
    r"exit code [1-9]|exited with code [1-9]|Process completed with exit code|^E\s{2,}|npm ERR!|\bERR!|"
    r"\bcannot find\b|\bundefined reference\b|\bnot found\b|SyntaxError|TypeError|ImportError|ModuleNotFoundError)",
    re.IGNORECASE)
CONTEXT_BEFORE, CONTEXT_AFTER = 2, 3
MAX_LINES_PER_STEP = 40
MAX_LINES_TOTAL = 140
MAX_LINE_CHARS = 300

PYTEST_ID = re.compile(r"(?:FAILED|ERROR)\s+([\w./\\-]+\.py)::([\w\[\]./:-]+)")
TRACEBACK_FILE = re.compile(r'File "([^"]+)", line (\d+)')
PATH_LINE = re.compile(r"((?:[\w.@-]+/)*[\w.@-]+\.(?:py|js|mjs|cjs|jsx|ts|tsx|go|rs|java|kt|rb|php|c|cc|cpp|h|hpp|cs|swift|"
                       r"vue|svelte|scala|ex|exs|sh|yml|yaml|toml)):(\d+)(?::\d+)?")
JEST_FAIL = re.compile(r"^\s*FAIL\s+([\w./@-]+\.(?:js|jsx|ts|tsx|mjs|cjs))")
GO_FAIL = re.compile(r"--- FAIL: (\w+)")


@dataclass
class StepFailure:
    job: str
    step: str
    lines: list[str] = field(default_factory=list)


def _split_line(raw: str) -> tuple[str, str, str]:
    """(job, step, text) of a `gh run view --log-failed` line; plain logs give ("", "", text)."""
    parts = raw.split("\t", 2)
    if len(parts) == 3:
        return parts[0].strip(), parts[1].strip(), TIMESTAMP.sub("", parts[2])
    return "", "", TIMESTAMP.sub("", raw)


def _pick(lines: list[str], limit: int) -> list[str]:
    """Lines around the error lines (context before/after), in order; the tail when nothing looks like an error."""
    hits = [i for i, line in enumerate(lines) if ERROR_LINE.search(line)]
    if not hits:
        return lines[-min(limit, 12):]
    keep: set[int] = set()
    for index in hits:
        keep.update(range(max(0, index - CONTEXT_BEFORE), min(len(lines), index + CONTEXT_AFTER + 1)))
    picked, previous = [], None
    for j in sorted(keep):
        if previous is not None and j != previous + 1:
            picked.append("...")
        picked.append(lines[j])
        previous = j
    if len(picked) > limit:                         # the last errors are usually the conclusive ones
        picked = ["...", *picked[-(limit - 1):]]
    return picked


def summarize_log(log: str, default_job: str = "") -> list[StepFailure]:
    groups: dict[tuple[str, str], list[str]] = {}
    for raw in (log or "").splitlines():
        job, step, text = _split_line(raw)
        text = GITLAB_SECTION.sub("", text).rstrip()
        if NOISE.match(text):
            continue
        groups.setdefault((job or default_job, step), []).append(text[:MAX_LINE_CHARS])
    failures, total = [], 0
    for (job, step), lines in groups.items():
        picked = _pick(lines, MAX_LINES_PER_STEP)
        picked = picked[:max(0, MAX_LINES_TOTAL - total)]
        total += len(picked)
        if picked:
            failures.append(StepFailure(job, step, picked))
    return failures


def _in_repo(raw: str, repo: Path) -> str | None:
    """Relative path of a CI path in the repository: absolute checkout prefixes are dropped part by part."""
    parts = Path(raw.replace("\\", "/")).parts
    parts = parts[1:] if parts and parts[0] == "/" else parts
    if ".." in parts:
        return None                                  # a log line naming "../x" never points the agent out of the repository
    for start in range(len(parts)):
        candidate = Path(*parts[start:]) if parts[start:] else None
        if candidate is not None and (repo / candidate).is_file():
            return candidate.as_posix()
    return None


def map_locations(lines: list[str], repo: Path) -> dict[str, list[str]]:
    """{"tests": [...], "files": ["path:line", ...]} found in the lines (only paths that exist in the repository)."""
    tests: list[str] = []
    files: list[str] = []

    def add_file(path: str, line: str | None) -> None:
        relative = _in_repo(path, repo)
        if relative:
            entry = f"{relative}:{line}" if line else relative
            if entry not in files:
                files.append(entry)

    for text in lines:
        for match in PYTEST_ID.finditer(text):
            relative = _in_repo(match.group(1), repo) or match.group(1)
            test_id = f"{relative}::{match.group(2)}"
            if test_id not in tests:
                tests.append(test_id)
            add_file(match.group(1), None)
        for match in TRACEBACK_FILE.finditer(text):
            add_file(match.group(1), match.group(2))
        for match in PATH_LINE.finditer(text):
            add_file(match.group(1), match.group(2))
        match = JEST_FAIL.search(text)
        if match:
            add_file(match.group(1), None)
        for match in GO_FAIL.finditer(text):
            if match.group(1) not in tests:
                tests.append(match.group(1))
    return {"tests": tests[:20], "files": files[:20]}


class CiRounds:
    """Failing CI heads per (chat, repository, branch): the bound of the fix -> push -> CI loop."""

    def __init__(self) -> None:
        self._failed: dict[tuple[str, str, str], list[str]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def key(conversation_id: str, repo: Path, branch: str) -> tuple[str, str, str]:
        return conversation_id, str(Path(repo).resolve()), branch

    def record_failure(self, key: tuple[str, str, str], head: str) -> int:
        with self._lock:
            heads = self._failed.setdefault(key, [])
            if head not in heads:
                heads.append(head or f"unknown-{len(heads)}")
            return len(heads)

    def rounds(self, key: tuple[str, str, str]) -> int:
        with self._lock:
            return len(self._failed.get(key, []))

    def reset(self, key: tuple[str, str, str]) -> None:
        with self._lock:
            self._failed.pop(key, None)


CI_ROUNDS = CiRounds()
