"""
A coding report whose claim the record of the turn CONTRADICTS gets one rewrite before it closes (agent.
coding_claim_rewrite, T9; called by final_rewrites.review).

Before: "all tests pass" after a run_tests that failed was saved as written, and the claim check of the review layer
(engine/agents/review/claims.py, after the loop) added a correction block under it: the wrong claim and its
correction both stayed in the chat. Now the same check runs on the final answer about to be saved:

  contradicted   the evidence says the opposite (the last run_tests failed, the full suite fails after the last
                 change): the answer is withdrawn (never saved, like the other final rewrites) and one note gives the
                 facts; the next answer replaces it
  unsupported    no evidence either way: left to the correction block, as before (asking again would only redo work)
  again          the rewrite still contradicts the record: saved, and the correction block of the review layer stays
                 the fallback (one rewrite per turn)

Only the main coding agent (never plan, restricted or delegated runs), never with the verification level "off" (no
claim check at all). The claims are found by regular expressions first and the evidence is read only when there is
one: a turn without a contradiction costs no token and leaves the prompts byte-identical.
"""

from __future__ import annotations

from typing import Any

MAX_FACTS = 3
SENTENCE_CHARS = 140
NOTE = ("[System note] Your final report says what the record of this turn contradicts: {facts}. Write the final "
        "report again with the record: say plainly what failed or is not done, and claim nothing the record does not "
        "show.")


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "coding_claim_rewrite", True))


def applies(loop: Any) -> bool:
    """The main coding agent's turn, with a claim check (verification level not "off"), not asked yet."""
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if config is None or context is None or not getattr(config, "coding", False) or getattr(loop, "_claims_noted", False):
        return False
    if getattr(context, "plan_mode", False) or getattr(context, "restricted", False) \
            or getattr(context, "delegation_depth", 0) or getattr(context, "verification_level", None) == "off":
        return False
    return enabled(getattr(getattr(loop, "_services", None), "settings", None))


def contradicted(loop: Any, text: str) -> list:
    """The claims of the answer the evidence of the turn contradicts ([] at once when the answer makes no claim)."""
    from engine.agents.review.claims import CONTRADICTED, extract_claims, judge

    claims = extract_claims(text or "") if (text or "").strip() else []
    if not claims:
        return []
    from engine.agents.review.evidence_port import collect_evidence
    evidence = collect_evidence(loop)
    return [claim for claim in (judge(claim, evidence) for claim in claims) if claim.status == CONTRADICTED]


def note(claims: list) -> str:
    """The note with the facts: each contradicted sentence with what the record says (English, for the model)."""
    facts = []
    for claim in claims:
        fact = f'"{claim.sentence[:SENTENCE_CHARS]}" (the record: {claim.note.get("text", "")})'
        if fact not in facts:
            facts.append(fact)
    return NOTE.format(facts="; ".join(facts[:MAX_FACTS]))


def due(loop: Any, turn: Any) -> str:
    """The note when the answer is to be written again, else "" (final_rewrites sets _claims_noted: once a turn)."""
    if getattr(turn, "done_reason", None) == "length" or not applies(loop):
        return ""
    claims = contradicted(loop, turn.content or "")
    return note(claims) if claims else ""


__all__ = ["applies", "contradicted", "due", "enabled", "note"]
