"""
Adversarial verification of review findings (TODO_LIST.md RG-7; agent.review_adversarial, off by default).

Small reviewers report problems that are not there. After the deterministic re-check (finding_check.py), every
reviewer finding still shown is handed to N independent verifiers, each a fresh context asked to REFUTE it:

  count     N from the effort of the turn (VERIFIERS_BY_EFFORT: fast 1, normal 3, deep 5, heavy 7);
            agent.review_verifiers > 0 fixes it; never above MAX_VERIFIERS
  vote      each verifier answers refuted or stands (JSON, or the first word), with a severity and a failure scenario
            when it stands. A finding is dismissed only by a strict majority of the votes cast (refuted > upheld): a
            tie, or no readable vote, keeps it as it was (an unreadable verifier never removes a finding: recall first).
            Once one side holds a majority of N the calls still queued for that finding are skipped
  carried   Finding.votes {"upheld", "refuted", "abstained", "verifiers"}; Finding.failure_scenario (the first
            upholding verifier's); an upheld finding's severity becomes the median of the reviewer's and the upholding
            verifiers' severities
  workflow  all verifier calls of a review are one fan-out: `width` at once (review_panel.parallel_reviewers: the model
            server's free request slots when no other turn runs, else 1), the others queued behind them; at most
            MAX_VOTED_FINDINGS findings per review, highest severity first (the others keep their state, with no votes)

The verifier (default_verifier_factory) is the reviewer's own agent session (reviewer.AgentReviewSession) with the
verifier's role, a few steps and the review's read-only tools minus run_tests: it never edits and never runs code.
Its task holds the finding, the cited code and the diff of that file (verifier_task); a pull request's diff stays
data (the panel's notes say so).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.agents.review.findings import (CONFIRMED, HIGH, LOW, MEDIUM, UNVERIFIED, Finding, extract_json,
                                           normalize_severity)

logger = logging.getLogger(__name__)

VERIFIERS_BY_EFFORT = {"fast": 1, "normal": 3, "deep": 5, "heavy": 7}
DEFAULT_EFFORT = "normal"
MAX_VERIFIERS = 9
MAX_VOTED_FINDINGS = 8
VERIFIER_STEPS = 4
MAX_FILE_DIFF_CHARS = 3000
MAX_REQUEST_CHARS = 600
MAX_SCENARIO_CHARS = 400
SEVERITY_RANK = {HIGH: 0, MEDIUM: 1, LOW: 2}
REFUTED_WORDS = {"refuted", "refute", "refutes", "not_confirmed", "unconfirmed", "false_positive", "rejected",
                 "invalid", "wrong", "no"}
STANDS_WORDS = {"stands", "stand", "upheld", "uphold", "confirmed", "valid", "real", "true_positive", "yes", "correct"}
VERIFIER_ROLE = """You are an adversarial verifier of a code review. Another reviewer reported ONE problem in a change.
Your job is to REFUTE it: assume it is a false alarm until the code proves otherwise. You may read the code with the
read-only tools; you must NOT change any file and you never run code.

A finding STANDS only when you can name a concrete failure scenario: an input, a call or a sequence of events that
makes this code misbehave (a wrong result, a crash, a lost requirement, an unrequested change, a security hole).
It is REFUTED when the code handles that case, the cited code is not there, the claim misreads the diff, or the
problem is only style or taste.

Answer with ONLY this JSON:
{"verdict": "refuted" or "stands", "severity": "high|medium|low", "failure_scenario": "the concrete scenario (empty
when refuted)", "reason": "one sentence"}"""
VERIFIER_TASK = """Request the change was made for:
{request}

Finding to verify ({severity}, {category}), cited at {evidence}:
{message}

Code at the cited location:
```
{snippet}
```

Diff of {file}:
```diff
{diff}
```
{notes}
Try to refute this finding. Answer with the JSON of your role."""

VerifierSession = Any                       # .start(task) -> str (reviewer.ReviewSession)
VerifierFactory = Callable[[Finding, int], Awaitable[VerifierSession]]


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "agent", None), "review_adversarial", False) is True


def verifier_count(effort: str | None, settings: Any = None) -> int:
    """N of a review: agent.review_verifiers when > 0, else by the effort (unknown effort = normal)."""
    try:
        fixed = int(getattr(getattr(settings, "agent", None), "review_verifiers", 0) or 0)
    except (TypeError, ValueError):
        fixed = 0
    count = fixed if fixed > 0 else VERIFIERS_BY_EFFORT.get(str(effort or DEFAULT_EFFORT).strip().lower(),
                                                            VERIFIERS_BY_EFFORT[DEFAULT_EFFORT])
    return max(1, min(MAX_VERIFIERS, count))


# --------------------------------------------------------------------------- #
# A verifier's answer
# --------------------------------------------------------------------------- #

@dataclass
class Vote:
    stands: bool | None                     # None: no readable verdict (an abstention)
    severity: str | None = None
    scenario: str = ""
    reason: str = ""


def _word(text: str) -> str:
    return re.sub(r"[\s-]+", "_", str(text or "").strip().lower())


def _verdict(text: str) -> bool | None:
    word = _word(text)
    if word in REFUTED_WORDS or word.startswith(("not_confirmed", "refuted", "false_positive")):
        return False
    if word in STANDS_WORDS or word.startswith(("stands", "upheld", "confirmed")):
        return True
    return None


def parse_vote(answer: str) -> Vote:
    """The verifier's JSON (repaired like the reviewer's), else its first word; an unreadable answer abstains."""
    value = extract_json(answer or "")
    if isinstance(value, dict):
        raw = value.get("verdict") or value.get("decision") or value.get("result") or ""
        stands = _verdict(raw)
        if stands is None and isinstance(value.get("stands"), bool):
            stands = value["stands"]
        if stands is not None:
            scenario = str(value.get("failure_scenario") or value.get("scenario") or "").strip()
            return Vote(stands, normalize_severity(value.get("severity")) if stands else None,
                        scenario[:MAX_SCENARIO_CHARS] if stands else "", str(value.get("reason") or "")[:300])
    first = re.match(r"\W*([A-Za-z_-]+)", answer or "")
    stands = _verdict(first.group(1)) if first else None
    if stands is None and re.search(r"NOT[_\s-]+CONFIRMED|\bREFUTED\b", (answer or "").upper()):
        stands = False
    return Vote(stands, reason=" ".join((answer or "").split())[:300] if stands is not None else "")


def median_severity(original: str, others: list[str]) -> str:
    """The median of the reviewer's severity and the upholding verifiers' ones (the more severe on an even count)."""
    ranks = sorted(SEVERITY_RANK[s] for s in [original, *others] if s in SEVERITY_RANK)
    if not ranks:
        return original
    return next(name for name, rank in SEVERITY_RANK.items() if rank == ranks[(len(ranks) - 1) // 2])


# --------------------------------------------------------------------------- #
# The verifier's task
# --------------------------------------------------------------------------- #

def file_diff(diff: str, file: str, max_chars: int = MAX_FILE_DIFF_CHARS) -> str:
    """The part of a unified diff that changes `file` (matched by its path's end), cut to max_chars."""
    if not diff or not file:
        return ""
    wanted = Path(file).as_posix().lstrip("./")
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    for part in parts:
        header = part.split("\n", 1)[0]
        names = re.findall(r"[ab]/(\S+)", header)
        if any(wanted.endswith(name) or name.endswith(wanted) for name in names):
            return part[:max_chars] + ("\n... (cut)" if len(part) > max_chars else "")
    return ""


def cited_snippet(finding: Finding, root: Path | None) -> str:
    from engine.agents.review.finding_check import _resolve, snippet_of

    path = _resolve(root, finding.file) if root is not None else None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path and path.is_file() else []
    except OSError:
        lines = []
    return snippet_of(lines, finding.line) or finding.snippet or "(the cited file could not be read)"


def verifier_task(finding: Finding, root: Path | None, diff: str, request: str = "", notes: list[str] | None = None) -> str:
    relative = finding.file
    if root is not None and finding.file and Path(finding.file).is_absolute():
        try:
            relative = Path(finding.file).resolve().relative_to(Path(root).resolve()).as_posix()
        except ValueError:
            pass
    return VERIFIER_TASK.format(
        request=(request or "(not given)")[:MAX_REQUEST_CHARS], severity=finding.severity, category=finding.category,
        evidence=finding.evidence or relative or "-", message=finding.message, snippet=cited_snippet(finding, root),
        file=relative or "the change", diff=file_diff(diff, relative) or "(this file is not in the diff)",
        notes=("\n" + "\n".join(notes) + "\n") if notes else "")


# --------------------------------------------------------------------------- #
# The vote
# --------------------------------------------------------------------------- #

def eligible(findings: list[Finding], limit: int = MAX_VOTED_FINDINGS) -> list[Finding]:
    """The reviewer findings still shown, highest severity first, at most `limit`."""
    shown = [f for f in findings if f.source == "reviewer" and f.verification != UNVERIFIED and not f.votes]
    return sorted(shown, key=lambda f: SEVERITY_RANK.get(f.severity, 3))[:max(0, limit)]


def apply_votes(finding: Finding, votes: list[Vote], count: int) -> bool:
    """Records the votes on the finding and dismisses it on a strict majority of refutations; True = kept."""
    upheld = [vote for vote in votes if vote.stands is True]
    refuted = [vote for vote in votes if vote.stands is False]
    finding.votes = {"upheld": len(upheld), "refuted": len(refuted), "abstained": len(votes) - len(upheld) - len(refuted),
                     "verifiers": count}
    if len(refuted) > len(upheld):
        finding.verification = UNVERIFIED
        reason = next((vote.reason for vote in refuted if vote.reason), "")
        finding.verification_note = (f"refuted by {len(refuted)} of {len(votes)} verifiers"
                                     + (f": {reason}" if reason else ""))[:300]
        return False
    if upheld:
        finding.failure_scenario = next((vote.scenario for vote in upheld if vote.scenario), "")
        finding.severity = median_severity(finding.severity, [v.severity for v in upheld if v.severity])
        if len(upheld) > count / 2:
            finding.verification = CONFIRMED
            finding.verification_note = f"upheld by {len(upheld)} of {count} verifiers"
    return True


async def vote_findings(findings: list[Finding], factory: VerifierFactory, task_for: Callable[[Finding], str],
                        count: int, width: int = 1, limit: int = MAX_VOTED_FINDINGS) -> dict:
    """
    Hands each eligible finding to `count` verifiers (fresh sessions from factory(finding, index)), `width` calls at
    once, the rest queued; marks the findings in place (apply_votes). Never raises: a failing verifier abstains.
    Returns {"voted", "kept", "refuted", "calls", "skipped", "verifiers", "width", "seconds"}.
    """
    started = time.monotonic()
    chosen = eligible(findings, limit)
    gate = asyncio.Semaphore(max(1, width))
    ballots: dict[int, list[Vote]] = {id(f): [] for f in chosen}
    counts = {"calls": 0, "skipped": 0}

    def decided(finding: Finding) -> bool:
        votes = ballots[id(finding)]
        return max(sum(v.stands is True for v in votes), sum(v.stands is False for v in votes)) > count / 2

    async def one(finding: Finding, index: int) -> None:
        async with gate:
            if decided(finding):                       # a majority already: this call is not needed
                counts["skipped"] += 1
                return
            counts["calls"] += 1
            try:
                session = await factory(finding, index)
                vote = parse_vote(await session.start(task_for(finding)))
            except Exception as exc:                   # a verifier that fails abstains; the finding stays
                logger.warning("Verifier %d of a finding failed: %s", index + 1, exc)
                vote = Vote(None)
            ballots[id(finding)].append(vote)

    await asyncio.gather(*(one(finding, index) for index in range(count) for finding in chosen))
    kept = sum(apply_votes(finding, ballots[id(finding)], count) for finding in chosen)
    return {"voted": len(chosen), "kept": kept, "refuted": len(chosen) - kept, "calls": counts["calls"],
            "skipped": counts["skipped"], "verifiers": count, "width": max(1, width),
            "seconds": round(time.monotonic() - started, 2)}


def vote_summary(result: dict) -> str:
    """One line for the model and the logs ("" when nothing was voted)."""
    if not result or not result.get("voted"):
        return ""
    return (f"Adversarial verification: {result['voted']} finding(s) each given to {result['verifiers']} verifier(s) "
            f"({result['width']} at once): {result['kept']} kept, {result['refuted']} refuted by a majority.")


def default_verifier_factory(context: Any, tools: tuple[str, ...]) -> VerifierFactory:
    """A fresh reviewer session per verifier: the verifier's role, VERIFIER_STEPS steps, no run_tests."""
    from engine.agents.review.reviewer import AgentReviewSession, choose_review_model

    allowed = tuple(tool for tool in tools if tool != "run_tests")
    chosen: dict = {}

    async def factory(finding: Finding, index: int) -> VerifierSession:
        if "model" not in chosen:
            chosen["model"] = await choose_review_model(context)
        model = chosen["model"]
        if model is None:
            raise RuntimeError("no model for the verifiers")
        return AgentReviewSession(context, model, VERIFIER_STEPS, tools=allowed if model.has_tools else (),
                                  role=VERIFIER_ROLE)
    return factory

