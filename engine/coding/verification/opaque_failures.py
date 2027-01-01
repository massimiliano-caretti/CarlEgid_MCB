"""
Failures of a run that reports no test names: a generic command, `npm test`, `make test`, or a suite that broke
before reporting ("[run]::pytest"). The whole run is ONE test id, so once it failed in the baseline every later
failure looked "already failing", also when the turn had just broken something else.

  failing_lines(output, code)   the normalized lines that report a failure (no times, addresses, line numbers, temporary
                                folders, totals); None when there are too many to compare
  new_lines(before, now)        the lines of now that were not there before the changes ([] = the same failure or less)
"""

from __future__ import annotations

import re

MAX_LINES, MAX_CHARS = 400, 200

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
FAILURE = re.compile(r"\b(?:fail(?:s|ed|ure)?|not ok|error|panic(?:ked)?|fatal|assert(?:ion)?|undefined|unresolved|"
                     r"mismatch|wrong|cannot|expected|traceback)\b|\w(?:Error|Exception)\b|\berror\[|[✗✘✖✕×❌]",
                     re.IGNORECASE)
PASSING = re.compile(r"^\s*(?:ok\b|pass(?:ed)?\b|[✓✔√✅])|(?:\.\.\.|\s)(?:ok|passed)\s*$", re.IGNORECASE)
TOTALS = re.compile(r"\b\d+\s+(?:tests?|specs?|failed|failures?|errors?|failing|passed|passing|assertions?)\b"
                    r"(?=\s*(?:[,;)|/=]|$|in\b|of\b))|"
                    r"\b(?:tests?|fail(?:ed|ures?)?|errors?|pass(?:ed)?|skipped)\s*[:=]?\s*\d+\s*(?:$|,)|"
                    r"^\s*(?:make|npm|yarn|pnpm)\b.*\b(?:error|ERR!)", re.IGNORECASE)
NOISE = (
    (re.compile(r"\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:[.,]\d+)?)?Z?|\b\d\d:\d\d:\d\d(?:[.,]\d+)?\b"), "<time>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<address>"),
    (re.compile(r"\(?\b\d+(?:\.\d+)?\s?(?:ms|µs|us|s|sec|seconds)\b\)?"), "<duration>"),
    (re.compile(r"(?:/private)?/(?:tmp|var/folders)/[^\s'\"):,]*/"), "<tmp>/"),
    (re.compile(r"(?<=[\w)\]]):\d+(?::\d+)?(?=\b|:|$)"), ":<line>"),
    (re.compile(r"\b(line|pid|process|thread)\s+\d+", re.IGNORECASE), r"\1 <n>"),
)


def failing_lines(output: str, code: int) -> list[str] | None:
    found: dict[str, None] = {}
    for raw in ANSI.sub("", output or "").splitlines():
        line = raw.strip()
        if not line or PASSING.search(line) or TOTALS.search(line) or not FAILURE.search(line):
            continue
        for pattern, name in NOISE:
            line = pattern.sub(name, line)
        found.setdefault(" ".join(line.split())[:MAX_CHARS])
        if len(found) > MAX_LINES:
            return None
    return list(found) or [f"exit code {code}"]


def new_lines(before: list[str] | None, now: list[str] | None) -> list[str]:
    if before is None or now is None:
        return []                                             # not measured then: nothing to tell apart
    known = set(before)
    return [line for line in now if line not in known]


__all__ = ["failing_lines", "new_lines"]
