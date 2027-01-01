"""
The cause class of a diagnosis (EV-2, EV26-02), named by code from the findings the diagnosis already gathered
(divergence.py): no model, nothing read again.

  capability_unavailable  something the turn needed was not there: a model, a backend, a package, an asset ("not
                          installed", "not available", "not loaded", "no module named", "model ... not found")
  stale_context           the model worked from an outdated or cut view: the prompt almost filled its window (the start
                          of the conversation may have been cut), a compaction failed, a file changed since it was read
  tool_failure            a tool call failed and was never fixed, the loop could not recover a call, an error line
  wrong_answer            everything ran, but the result is not what was asked: a length / resolution / frame rate told
                          differently, quality lowered, cut short, a visual check that found a problem, a claim of an
                          edit or an agent's work not backed, a failed effect receipt
  unknown                 no finding points anywhere

causation is "supported" when exactly one class has evidence, "uncertain" otherwise: several classes (the first of
ORDER is named, the others listed: a missing capability usually causes the failures and the wrong result that
follow), or none. The diagnosed turn can then be pinned as a regression case of the lab, ONLY on the user's click
(the "diagnosis" card, interface/js/components/replay_card_diagnosis.js, through SG-4's pin with EV-9's set): nothing
here writes anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.agents.runs.diagnosis.divergence import Finding

CAPABILITY_UNAVAILABLE, STALE_CONTEXT, TOOL_FAILURE, WRONG_ANSWER, UNKNOWN = (
    "capability_unavailable", "stale_context", "tool_failure", "wrong_answer", "unknown")
ORDER = (CAPABILITY_UNAVAILABLE, STALE_CONTEXT, TOOL_FAILURE, WRONG_ANSWER)
SUPPORTED, UNCERTAIN = "supported", "uncertain"
MAX_EVIDENCE = 3

CAPABILITY = re.compile(r"not installed|not available|\bunavailable\b|not loaded|could not (?:load|download)|"
                        r"no module named|not supported|\bunsupported\b|\bno (?:model|backend|engine|gpu|voice)\b|"
                        r"\bmodel ['\"`]?[\w.:/-]+['\"`]? (?:is |was )?not found|command not found|"
                        r"missing (?:model|package|dependency|module)",
                        re.IGNORECASE)
STALE = re.compile(r"\bstale\b|out of date|\boutdated\b|changed since|modified since|no longer (?:matches|exists)|"
                   r"almost full|conversation may have been cut|context_almost_full|compaction_failed", re.IGNORECASE)
TOOL_LOOP = re.compile(r"^(?:tool_call_unrecovered|truncated_tool_calls|backend_interrupted|model_stalled|"
                       r"impasse_stop|same_failure):")
CLAIM_LOOP = re.compile(r"^(?:edit_claim|agent_claim|harness_announced):")
RECEIPT_FAILED = re.compile(r"fail|missing|mismatch|not (?:found|made|sent|written)", re.IGNORECASE)
ASKED_VS_TOLD = ("length", "resolution", "frame rate")


@dataclass
class CauseClass:
    cause: str
    causation: str
    evidence: list[str] = field(default_factory=list)      # the finding lines of the named class
    also: list[str] = field(default_factory=list)          # the other classes that have evidence

    def line(self) -> str:
        also = f" (also evidence of: {', '.join(self.also)})" if self.also else ""
        return f"{self.cause}, causation {self.causation}{also}"


def class_of(finding: Finding) -> str | None:
    """The cause class one finding is evidence of (None: evidence of none, e.g. a refusal fixed on retry)."""
    kind, text = finding.kind, finding.text
    if kind in ASKED_VS_TOLD:
        return None if "corrected later" in text else WRONG_ANSWER
    if kind in ("quality lowered", "cut short"):
        return WRONG_ANSWER
    if kind == "visual check":
        return WRONG_ANSWER if text.endswith("(a problem)") else None
    if kind == "receipt":
        return WRONG_ANSWER if RECEIPT_FAILED.search(text) else None
    if kind == "loop":
        if STALE.search(text):
            return STALE_CONTEXT
        if TOOL_LOOP.search(text):
            return TOOL_FAILURE
        return WRONG_ANSWER if CLAIM_LOOP.search(text) else None
    if kind in ("failed, not fixed", "error", "refused", "model", "not loaded / missing", "fallback"):
        if CAPABILITY.search(text):
            return CAPABILITY_UNAVAILABLE
        if STALE.search(text):
            return STALE_CONTEXT
        if kind in ("failed, not fixed", "error", "refused") or (kind == "model" and " error: " in text):
            return TOOL_FAILURE
    return None


def classify(found: list[Finding]) -> CauseClass:
    """The cause class of a diagnosed turn from its findings (module docstring)."""
    evidence: dict[str, list[str]] = {}
    for finding in found:
        name = class_of(finding)
        if name is not None:
            evidence.setdefault(name, []).append(finding.line())
    present = [name for name in ORDER if name in evidence]
    if not present:
        return CauseClass(UNKNOWN, UNCERTAIN)
    return CauseClass(present[0], SUPPORTED if len(present) == 1 else UNCERTAIN,
                      evidence[present[0]][:MAX_EVIDENCE], present[1:])


# --------------------------------------------------------------------------- #
# The offer: a card on the answer, the pin only on the user's click
# --------------------------------------------------------------------------- #

CARD_KIND = "diagnosis"
REQUEST_CHARS, EVIDENCE_CHARS = 160, 240


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def offer_card(chat_id: str, message_id: str, turn: int, request: str, cause: CauseClass) -> dict | None:
    """The "diagnosis" card (a file-less attachment on the answer): the cause class with its evidence and the ids the
    card's buttons pin (POST /api/chat/{chat}/turns/{message}/pin). None without a message to pin. Masked."""
    if not chat_id or not message_id:
        return None
    from engine.coding.verification.security.secret_scan import mask_secrets
    from engine.core.ids import new_id

    def masked(text: str, limit: int) -> str:
        return mask_secrets(_short(text, limit))[0]

    return {"id": new_id(), "kind": CARD_KIND, "name": "diagnosis", "chat_id": chat_id, "message_id": message_id,
            "turn": turn, "request": masked(request, REQUEST_CHARS), "cause": cause.cause,
            "causation": cause.causation, "evidence": [masked(line, EVIDENCE_CHARS) for line in cause.evidence],
            "also": list(cause.also)}
