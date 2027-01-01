"""
Re-check of the independent reviewer's findings before they are reported or sent back as fix requests.

Small reviewers hallucinate: a file that does not exist, a line past the end of the file, code that is not there,
a "failing" test that passes. Every reviewer finding of severity medium or high is re-checked cheaply:
  1. deterministic checks first (no model):
       - the cited file exists in the project (a file named in the diff may have been deleted: undecided)
       - the cited line exists in it
       - code quoted in the message (`like_this(...)`) is in the file, near the cited line when one is given
       - a cited test id: it fails in the evidence of the turn (confirmed) or passes after the last change (refuted)
  2. otherwise ONE short question to the resident model (side question of the turn: its prompt cache is reused)
     with the cited snippet: CONFIRMED or NOT_CONFIRMED.
A finding that is refuted or explicitly NOT_CONFIRMED becomes verification="unverified": it stays listed (marked) on
the verification card but is no longer blocking, so it is never sent to the agent as a fix request.
Without a model, without a deterministic answer or with an unclear model answer the finding is left as it is.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Awaitable, Callable

from engine.agents.review.findings import BLOCKING, CONFIRMED, UNVERIFIED, Finding

logger = logging.getLogger(__name__)

Ask = Callable[..., Awaitable[str]]

QUOTED = re.compile(r"`([^`\n]{3,120})`")
NEAR_LINES = 8
SNIPPET_CONTEXT = 6
MAX_MODEL_CHECKS = 6
MODEL_ANSWER_TOKENS = 80
CHECK_REQUEST = (
    "[Check of a code review finding - internal request, not from the user] A reviewer reported this problem:\n"
    "\"{message}\" (cited: {evidence})\n\nThe code at that location is:\n```\n{snippet}\n```\n"
    "Judge ONLY from this code: does it really have this problem? Answer with one word first, CONFIRMED or "
    "NOT_CONFIRMED, then one short reason. Do not call tools."
)


def _resolve(root: Path | None, file: str) -> Path | None:
    if not file:
        return None
    path = Path(file)
    if not path.is_absolute():
        if root is None:
            return None
        path = Path(root) / path
    try:
        resolved = path.resolve()
        if root is not None and Path(root).resolve() not in resolved.parents and resolved != Path(root).resolve():
            return None
        return resolved
    except OSError:
        return None


def _looks_like_code(text: str) -> bool:
    return bool(re.search(r"[()\[\]=.:_<>]|\w\s\w", text)) and not text.strip().isdigit()


def quoted_code(message: str) -> list[str]:
    return [q.strip() for q in QUOTED.findall(message or "") if _looks_like_code(q)]


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def snippet_of(lines: list[str], line: int | None) -> str:
    if not lines:
        return ""
    center = (line or 1) - 1
    start, end = max(0, center - SNIPPET_CONTEXT), min(len(lines), center + SNIPPET_CONTEXT + 1)
    return "\n".join(f"{n + 1:>5}  {lines[n]}" for n in range(start, end))


def _test_name(finding: Finding) -> str:
    match = re.search(r"[\w./-]+::[\w\[\]./:-]+|\btest_\w+", finding.evidence or "")
    return match.group(0) if match else ""


def deterministic_check(finding: Finding, root: Path | None, evidence=None, diff: str = "") -> tuple[bool | None, str]:
    """(True = confirmed, False = refuted, None = undecided, reason)."""
    if finding.file:
        path = _resolve(root, finding.file)
        if path is None:
            return None, ""
        if not path.is_file():
            if Path(finding.file).name in (diff or ""):
                return None, ""                                   # maybe deleted by the turn: the model decides
            return False, f"the cited file {finding.file} does not exist"
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None, ""
        if finding.line and finding.line > len(lines) + 1:
            return False, f"line {finding.line} is beyond the end of {finding.file} ({len(lines)} lines)"
        quotes = quoted_code(finding.message)
        if quotes:
            whole = _normalise("\n".join(lines))
            if finding.line:
                start, end = max(0, finding.line - 1 - NEAR_LINES), min(len(lines), finding.line + NEAR_LINES)
                near = _normalise("\n".join(lines[start:end]))
            else:
                near = whole
            if any(_normalise(q) in near for q in quotes):
                return True, "the quoted code is at the cited location"
            if not any(_normalise(q) in whole for q in quotes):
                return False, "the quoted code is not in the cited file"
        return None, ""
    test = _test_name(finding)
    if test and evidence is not None:
        runs = list(getattr(evidence, "test_runs", []) or [])
        short = test.split("::")[-1]
        if any(any(short in failing for failing in run.failing) for run in runs):
            return True, f"{test} fails in the test runs of the turn"
        last = runs[-1] if runs else None
        claims_failure = re.search(r"\bfail|\berror|\bbroken|\bred\b", finding.message or "", re.IGNORECASE)
        if last is not None and last.ok and last.after_last_edit and last.passed and claims_failure:
            return False, f"{test} passes in the last run after the last change"
    return None, ""


def parse_verdict(answer: str) -> bool | None:
    text = (answer or "").upper().replace("-", "_")
    if re.search(r"NOT[_\s]+CONFIRMED|UNCONFIRMED", text):
        return False
    if "CONFIRMED" in text:
        return True
    return None


async def model_check(finding: Finding, root: Path | None, ask: Ask) -> tuple[bool | None, str]:
    path = _resolve(root, finding.file)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path and path.is_file() else []
    except OSError:
        lines = []
    snippet = snippet_of(lines, finding.line) or finding.snippet
    if not snippet:
        return None, ""
    answer = await ask(CHECK_REQUEST.format(message=finding.message[:600], evidence=finding.evidence, snippet=snippet),
                       max_answer_tokens=MODEL_ANSWER_TOKENS)
    verdict = parse_verdict(answer)
    if verdict is None:                           # empty or unclear answer: undecided, the finding keeps its severity
        return None, ""
    return verdict, " ".join((answer or "").split())[:200]


async def verify_findings(findings: list[Finding], root, evidence=None, ask: Ask | None = None,
                          diff: str = "") -> dict:
    """
    Marks each medium/high reviewer finding confirmed or unverified (in place). Returns counts
    {"checked", "confirmed", "unverified"}. Never raises.
    """
    counts = {"checked": 0, "confirmed": 0, "unverified": 0}
    root = Path(root) if root else None
    asked = 0
    for finding in findings:
        if finding.source != "reviewer" or finding.severity not in BLOCKING or finding.verification:
            continue
        try:
            verdict, reason = deterministic_check(finding, root, evidence, diff)
            if verdict is None and ask is not None and asked < MAX_MODEL_CHECKS:
                asked += 1
                verdict, reason = await model_check(finding, root, ask)
        except Exception as exc:                          # a help: an error leaves the finding as it is
            logger.warning("Finding not re-checked: %s", exc)
            continue
        if verdict is None:
            continue
        counts["checked"] += 1
        finding.verification = CONFIRMED if verdict else UNVERIFIED
        finding.verification_note = reason
        counts["confirmed" if verdict else "unverified"] += 1
    return counts
