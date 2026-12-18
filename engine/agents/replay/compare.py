"""
The comparison of two snapshots of the same request (SG-4): before (the original turn, or a pinned case's baseline)
and after (the replay). One verdict per dimension, decided by code, each with its evidence:

  better | same | worse | not_comparable        (by "code"; the answer's correctness by "model" only when code cannot
                                                 decide and a judge's two-order vote agrees, judge() in replay_run)

  quality  status       the run's end: finished > question > the others (step limit, stuck, error, stop...)
           answer       empty / identical (whitespace aside) by code; else the model judge, or not comparable
                        (before / after: the words of each answer)
           tools        the same calls with the same arguments = same; else fewer / more failed calls
           files        broken (missing or empty) files, then fewer files = worse; the same kinds = same
           visual       the visual check's scores (mean, a step of VISUAL_STEP)
           checks       the check cards (verification status, the delivery report's tests) and effect receipts
           problems     denied calls, tool errors, errors, problem decisions, repairs (fewer = better)
  cost     first_token  the first model call's time to first token (TIME_TOLERANCE)
           total_time   the turn's wall time (TIME_TOLERANCE)
           tokens       prompt + output tokens (TOKEN_TOLERANCE)

The overall quality verdict is "worse" when any quality dimension is worse (a regression is a regression, whatever
improved beside it), "better" when one is better and none worse, "same" when every one decided is the same, else
not_comparable; the cost verdict the same way over the cost dimensions. Pure functions: data in, data out.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Any

BETTER, SAME, WORSE, NOT_COMPARABLE = "better", "same", "worse", "not_comparable"
VERDICTS = (BETTER, SAME, WORSE, NOT_COMPARABLE)
QUALITY = ("status", "answer", "tools", "files", "visual", "checks", "problems")
COST = ("first_token", "total_time", "tokens")
TIME_TOLERANCE = 0.15            # +-15 % of the time is "the same" (a run's noise on the same machine)
TOKEN_TOLERANCE = 0.10
VISUAL_STEP = 0.5                # a mean score that moves less is the same
DIFF_LINES = 12                  # changed lines of the answer shown as evidence
MAX_DIFF_WORDS = 4000            # words compared (beyond: the similarity of the beginning)
STATUS_RANK = {"finished": 2, "question": 1}
CHECK_RANK = {"ok": 3, "passed": 3, "partial": 2, "unverified": 1, "not_run": 1, "stale": 1, "issues": 0, "failed": 0}
_SPACES = re.compile(r"\s+")


def dimension(name: str, verdict: str, before: Any = None, after: Any = None, by: str = "code",
              **evidence: Any) -> dict[str, Any]:
    return {"dimension": name, "verdict": verdict, "before": before, "after": after, "by": by,
            "evidence": evidence}


def _ordered(before: float, after: float, lower_is_better: bool = True) -> str:
    if after == before:
        return SAME
    return BETTER if (after < before) == lower_is_better else WORSE


def _within(before: float | None, after: float | None, tolerance: float) -> str:
    """Lower is better, within +-tolerance of `before` the same; not comparable when either is unknown."""
    if before is None or after is None:
        return NOT_COMPARABLE
    if before <= 0:
        return SAME if after <= 0 else WORSE
    ratio = after / before
    return BETTER if ratio <= 1 - tolerance else WORSE if ratio >= 1 + tolerance else SAME


# --------------------------------------------------------------------------- #
# Quality dimensions
# --------------------------------------------------------------------------- #

def _status(before: dict, after: dict) -> dict:
    first, second = before.get("status") or "unknown", after.get("status") or "unknown"
    if "unknown" in (first, second):
        return dimension("status", NOT_COMPARABLE, first, second)
    return dimension("status", _ordered(STATUS_RANK.get(first, 0), STATUS_RANK.get(second, 0), lower_is_better=False),
                     first, second)


def answer_diff(first: str, second: str) -> dict[str, Any]:
    """Similarity (0-1), words added / removed and the first changed lines of two answers."""
    words_a, words_b = first.split()[:MAX_DIFF_WORDS], second.split()[:MAX_DIFF_WORDS]
    matcher = difflib.SequenceMatcher(None, words_a, words_b, autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    lines = [line for line in difflib.unified_diff(first.splitlines(), second.splitlines(), lineterm="", n=0)
             if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    return {"similarity": round(matcher.ratio(), 3), "added_words": added, "removed_words": removed,
            "diff": lines[:DIFF_LINES]}


def _answer(before: dict, after: dict, judged: dict | None) -> dict:
    first, second = str(before.get("answer") or ""), str(after.get("answer") or "")
    words = (len(first.split()), len(second.split()))       # shown as the dimension's before / after
    if _SPACES.sub(" ", first).strip() == _SPACES.sub(" ", second).strip():
        return dimension("answer", SAME, *words, similarity=1.0, diff=[])
    if not first.strip() or not second.strip():
        return dimension("answer", BETTER if first.strip() == "" else WORSE, *words, diff=[])
    evidence = answer_diff(first, second)
    if judged and judged.get("verdict") in VERDICTS:
        return dimension("answer", judged["verdict"], *words, by="model", judge=judged, **evidence)
    return dimension("answer", NOT_COMPARABLE, *words, **evidence, **({"judge": judged} if judged else {}))


def _failed(tools: list[dict]) -> int:
    return sum(1 for t in tools if t.get("denied") or t.get("ok") is False)


def _tools(before: dict, after: dict) -> dict:
    first, second = before.get("tools") or [], after.get("tools") or []
    calls_a = [(t["name"], t.get("signature")) for t in first]
    calls_b = [(t["name"], t.get("signature")) for t in second]
    counted_a, counted_b = Counter(calls_a), Counter(calls_b)
    missing = sorted(name for (name, _), n in (counted_a - counted_b).items() for _ in range(n))
    new = sorted(name for (name, _), n in (counted_b - counted_a).items() for _ in range(n))
    failed = (_failed(first), _failed(second))
    common = dict(before=len(first), after=len(second), missing=missing, new=new, failed_before=failed[0],
                  failed_after=failed[1])
    if calls_a == calls_b and failed[0] == failed[1]:
        return dimension("tools", SAME, **common)
    if failed[0] != failed[1]:
        return dimension("tools", _ordered(*failed), **common)
    return dimension("tools", NOT_COMPARABLE, **common)


def _broken(files: list[dict]) -> int:
    return sum(1 for f in files if not f.get("exists") or not f.get("size"))


def _files(before: dict, after: dict) -> dict:
    first, second = before.get("files") or [], after.get("files") or []
    kinds_a, kinds_b = sorted(f.get("kind") or "" for f in first), sorted(f.get("kind") or "" for f in second)
    common = dict(before=len(first), after=len(second), kinds_before=kinds_a, kinds_after=kinds_b,
                  broken_before=_broken(first), broken_after=_broken(second),
                  bytes_before=sum(int(f.get("size") or 0) for f in first),
                  bytes_after=sum(int(f.get("size") or 0) for f in second))
    if common["broken_before"] != common["broken_after"]:
        return dimension("files", _ordered(common["broken_before"], common["broken_after"]), **common)
    if len(second) < len(first):
        return dimension("files", WORSE, **common)
    if kinds_a == kinds_b:
        return dimension("files", SAME, **common)
    return dimension("files", NOT_COMPARABLE, **common)


def _visual(before: dict, after: dict) -> dict:
    first, second = before.get("visual") or [], after.get("visual") or []
    if not first or not second:
        return dimension("visual", NOT_COMPARABLE, first, second)
    mean_a, mean_b = sum(first) / len(first), sum(second) / len(second)
    verdict = SAME if abs(mean_b - mean_a) < VISUAL_STEP else BETTER if mean_b > mean_a else WORSE
    return dimension("visual", verdict, round(mean_a, 2), round(mean_b, 2), scores_before=first, scores_after=second)


def _check_rank(snapshot: dict) -> int | None:
    ranks = [CHECK_RANK.get(str(c.get("status")), 1) for c in snapshot.get("checks") or []]
    return min(ranks) if ranks else None


def _checks(before: dict, after: dict) -> dict:
    ranks = (_check_rank(before), _check_rank(after))
    receipts = ((before.get("receipts") or {}).get("failed", 0), (after.get("receipts") or {}).get("failed", 0))
    common = dict(checks_before=before.get("checks") or [], checks_after=after.get("checks") or [],
                  receipts_failed_before=receipts[0], receipts_failed_after=receipts[1])
    if receipts[0] != receipts[1]:
        return dimension("checks", _ordered(*receipts), **common)
    if None in ranks:
        return dimension("checks", NOT_COMPARABLE, **common)
    return dimension("checks", _ordered(ranks[0], ranks[1], lower_is_better=False), **common)


def _problems(before: dict, after: dict) -> dict:
    first, second = before.get("problems") or {}, after.get("problems") or {}
    total = (sum(first.values()), sum(second.values()))
    return dimension("problems", _ordered(*total), total[0], total[1], details_before=first, details_after=second)


# --------------------------------------------------------------------------- #
# Cost dimensions and the whole comparison
# --------------------------------------------------------------------------- #

def _tokens_of(snapshot: dict) -> int | None:
    tokens = snapshot.get("tokens") or {}
    values = [tokens.get("prompt"), tokens.get("output")]
    return sum(int(v) for v in values if v) if any(values) else None


def _cost(before: dict, after: dict) -> list[dict]:
    times_a, times_b = before.get("timings") or {}, after.get("timings") or {}
    first = (times_a.get("first_token_s"), times_b.get("first_token_s"))
    total = (times_a.get("total_s"), times_b.get("total_s"))
    tokens = (_tokens_of(before), _tokens_of(after))
    return [dimension("first_token", _within(*first, TIME_TOLERANCE), *first),
            dimension("total_time", _within(*total, TIME_TOLERANCE), *total),
            dimension("tokens", _within(*tokens, TOKEN_TOLERANCE), *tokens)]


def overall(dimensions: list[dict], names: tuple[str, ...]) -> str:
    """The verdict of a group of dimensions (module docstring)."""
    verdicts = [d["verdict"] for d in dimensions if d["dimension"] in names]
    if WORSE in verdicts:
        return WORSE
    if BETTER in verdicts:
        return BETTER
    return SAME if SAME in verdicts else NOT_COMPARABLE


def needs_judge(before: dict, after: dict) -> bool:
    """True when code cannot decide the answer: two non-empty answers that differ."""
    first, second = str(before.get("answer") or ""), str(after.get("answer") or "")
    return bool(first.strip() and second.strip()) and _SPACES.sub(" ", first).strip() != _SPACES.sub(" ", second).strip()


def compare(before: dict, after: dict, judged: dict | None = None) -> dict[str, Any]:
    """{"verdict": quality, "cost": cost verdict, "dimensions": [...]} of two snapshots of the same request."""
    dimensions = [_status(before, after), _answer(before, after, judged), _tools(before, after),
                  _files(before, after), _visual(before, after), _checks(before, after), _problems(before, after),
                  *_cost(before, after)]
    return {"verdict": overall(dimensions, QUALITY), "cost": overall(dimensions, COST), "dimensions": dimensions}
