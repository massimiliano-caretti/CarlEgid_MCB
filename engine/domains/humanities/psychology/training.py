"""
Fictional cases with known answers (simulated_cases.json): training mode for students and the accuracy check the
item asks for before any real use.

  cases()                       the list (id, title)
  case(id, reveal)              transcript and questionnaire answers; the answer key only with reveal=True
  evaluate(id, proposals)       a proposal list (ICD-11 codes, best first) against the key: hit at rank 1, in the
                                list at all, and the scale totals recomputed with scales.score() against the key
  accuracy(results)             top-1 / any-rank accuracy over several evaluations

Every case is invented: no real person, no real record.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from engine.domains.humanities.psychology import scales

SOURCE = Path(__file__).with_name("simulated_cases.json")


@lru_cache(maxsize=1)
def _load() -> tuple[dict, ...]:
    return tuple(json.loads(SOURCE.read_text(encoding="utf-8")))


def cases() -> list[dict]:
    return [{"id": c["id"], "title": c["title"]} for c in _load()]


def _get(case_id: str) -> dict:
    for item in _load():
        if item["id"] == case_id:
            return item
    raise ValueError(f"unknown training case {case_id!r}: {', '.join(c['id'] for c in _load())}")


def case(case_id: str, reveal: bool = False) -> dict:
    item = _get(case_id)
    out = {"id": item["id"], "title": item["title"], "fictional": True, "transcript": item["transcript"],
           "questionnaires": item["scales"]}
    if reveal:
        out["answer"] = item["answer"]
    return out


def _code(text: str) -> str:
    return str(text or "").strip().split()[0].upper() if str(text or "").strip() else ""


def evaluate(case_id: str, proposals: list[str]) -> dict:
    item = _get(case_id)
    expected = item["answer"]["icd11"].upper()
    codes = [_code(p) for p in proposals or []]
    # a parent category counts (6C40 for 6C40.1), a more specific child of the key counts too
    ranks = [i + 1 for i, c in enumerate(codes) if c and (c == expected or c.startswith(expected + ".")
                                                          or expected.startswith(c + "."))]
    scores = {key: scales.score(key, answers)["total"] for key, answers in item["scales"].items()}
    return {"case": case_id, "expected": f"{expected} {item['answer']['title']}", "proposed": codes,
            "top1": bool(ranks and ranks[0] == 1), "found_at_rank": ranks[0] if ranks else None,
            "scale_totals": scores, "scale_totals_match_key": scores == item["expected_scores"],
            "teaching_points": item["answer"]["teaching_points"], "differentials": item["answer"]["differentials"]}


def accuracy(results: list[dict]) -> dict:
    if not results:
        return {"cases": 0}
    return {"cases": len(results), "top1": round(sum(r["top1"] for r in results) / len(results), 3),
            "any_rank": round(sum(r["found_at_rank"] is not None for r in results) / len(results), 3)}
