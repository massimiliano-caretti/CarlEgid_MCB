"""
EV-3 (EV26-03): one evidence label per answer, derived ONLY from the checks that already ran in the turn (no model
call, no numeric probability until one is calibrated on separate data: L1.3, Q16-RAG).

  verified         verified by a check: the coding turn's verification card is "ok" (tests after the last change,
                   the claims supported), or every effect a tool declared was probed and found (receipts, SG-2)
  supported        supported by sources: the document check (engine/knowledge/grounding.py) backed every statement
  partly_supported some statements backed and some not, a check partly done ("partial") or one that found problems
                   ("issues"), a receipt that failed beside others that passed
  not_checked      checks were due and did not conclude: the verification card "unverified", the documents searched
                   with excerpts and the answer not checked, receipts not verified in time
  not_answerable   not answerable from the sources: a document-QA turn whose searches retrieved nothing relevant, or
                   whose excerpts back no statement of the answer

The checks combine to the weakest of their verdicts (verified > supported > partly_supported > not_checked);
not_answerable wins. A turn where no check ran (a plain chat) gets NO label, not "not checked".

  turn_label(grounding, records, documents_only, review, receipts)   {"label", "checks": [...]} | None (pure)
  label_turn(loop, grounding, records, documents_only)               stores it with the turn statistics of the answer
                                                                     (stats.turn.evidence, the footer of the message)
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

VERIFIED, SUPPORTED, PARTLY, NOT_CHECKED, NOT_ANSWERABLE = (
    "verified", "supported", "partly_supported", "not_checked", "not_answerable")
STRENGTH = {VERIFIED: 4, SUPPORTED: 3, PARTLY: 2, NOT_CHECKED: 1}
CARD_VERDICTS = {"ok": VERIFIED, "partial": PARTLY, "issues": PARTLY, "unverified": NOT_CHECKED}
PART = "evidence"                       # the key of the turn statistics (activity tracker's turn_extra)


# --------------------------------------------------------------------------- #
# One verdict per check that ran
# --------------------------------------------------------------------------- #

def _documents(grounding: Any, records: list, documents_only: bool) -> dict | None:
    """The document check and the searches of the turn (engine/knowledge/evidence.py SearchRecord)."""
    hits = sum(len(getattr(record, "hits", None) or []) for record in records or [])
    searched = any(getattr(record, "kind", "") == "tool" for record in records or [])
    if (searched or documents_only) and hits == 0 and (grounding is not None or searched):
        return {"check": "documents", "verdict": NOT_ANSWERABLE, "excerpts": 0}
    if grounding is not None:
        checked = int(getattr(grounding, "checked", 0) or 0)
        unsupported = len(getattr(grounding, "unsupported", None) or [])
        if checked == 0:
            return None                                       # no statement to check (a question back, a refusal)
        verdict = SUPPORTED if unsupported == 0 else NOT_ANSWERABLE if unsupported >= checked else PARTLY
        return {"check": "grounding", "verdict": verdict, "checked": checked, "unsupported": unsupported}
    if searched and hits:
        return {"check": "documents", "verdict": NOT_CHECKED, "excerpts": hits}
    return None


def _coding(review: Any) -> dict | None:
    """The coding turn's verification card (engine/agents/review/card.py status), when it was built."""
    card = getattr(review, "card", None) if review is not None else None
    status = str((card or {}).get("status") or "")
    if status not in CARD_VERDICTS:
        return None
    row = {"check": "verification", "verdict": CARD_VERDICTS[status], "status": status}
    claims = getattr(review, "claims", None)
    if claims is not None and getattr(claims, "claims", None):
        row["claims"] = len(claims.claims)
        row["claims_corrected"] = len(claims.corrections)
    return row


def _receipts(counts: dict | None) -> dict | None:
    """The effects tools declared, probed after their calls (loop/receipt_check.py counts)."""
    passed, failed, unknown = (int((counts or {}).get(key, 0)) for key in ("passed", "failed", "unknown"))
    if not (passed or failed or unknown):
        return None
    verdict = PARTLY if failed else NOT_CHECKED if unknown else VERIFIED
    return {"check": "receipts", "verdict": verdict, "passed": passed, "failed": failed, "unknown": unknown}


def turn_label(grounding: Any = None, records: list | None = None, documents_only: bool = False, review: Any = None,
               receipts: dict | None = None) -> dict | None:
    """The answer's label from the checks that ran (module docstring); None when none ran."""
    checks = [row for row in (_documents(grounding, records or [], documents_only), _coding(review),
                              _receipts(receipts)) if row is not None]
    if not checks:
        return None
    verdicts = [row["verdict"] for row in checks]
    label = NOT_ANSWERABLE if NOT_ANSWERABLE in verdicts else min(verdicts, key=STRENGTH.__getitem__)
    return {"label": label, "checks": checks}


# --------------------------------------------------------------------------- #
# Stored with the answer
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "agent", None), "evidence_labels", False) is True


def label_turn(loop: Any, grounding: Any, records: list | None, documents_only: bool) -> dict | None:
    """The label of this turn into the answer's turn statistics (shown in its footer). Never raises."""
    try:
        from engine.agents.loop.receipt_check import counts as receipt_counts
        from engine.agents.runs import activity

        found = turn_label(grounding, records, documents_only, getattr(loop, "turn_review", None),
                           receipt_counts(loop))
        tracker = activity.current()
        if found is not None and tracker is not None and isinstance(getattr(tracker, "turn_extra", None), dict):
            tracker.turn_extra[PART] = found
        return found
    except Exception as exc:                                 # a label is an extra: the answer stays as it is
        logger.warning("Evidence label not derived: %s", exc)
        return None


__all__ = ["NOT_ANSWERABLE", "NOT_CHECKED", "PARTLY", "SUPPORTED", "VERIFIED", "enabled", "label_turn", "turn_label"]
