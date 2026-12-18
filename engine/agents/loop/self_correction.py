"""
An earlier answer of the chat that a later tool result contradicts is corrected (SG-6, the owner 2026-12-18:
"correct itself"; agent.verified_results). The match is deterministic; the model only words the correction.

  claims      past_claims.of_loop: what the earlier answers told as done (restarted, created, pushed, sent, "it is
              running", "it has 120 lines"...), read once a turn at the first tool result
  gate        a result that names none of the claimed targets (past_claims.needle) is not read further: a turn with
              no claims, or a result about other things, costs a dictionary lookup and a substring test
  match       claim_evidence.evidence: what the result shows about a target; a claim of the same target whose kind the
              state contradicts (claim_words.CONTRADICTS: "running" by "inactive", "exists" by "absent", "pushed" by
              "not_pushed"...; a count by another number) is owed a correction
  note        one step note per new contradiction (at most MAX_NOTED a turn), before the next model call: the exact
              earlier sentence and the result's own line, and the request to correct it openly
  closing     the final answer that still does not correct it (it names neither a correction nor, with the target,
              a word of its state: claim_words.STRONG_CORRECTION / CORRECTED / NEGATED / STATE_WORDS) gets one line
              added by the code, quoting both (final_rewrites.review, the pattern of failure_report.closing)

Only the claims of the current chat's earlier answers; coding turns and delegated runs keep their own rules (as
failure_report: claim_rewrite.py reviews a coding report). A correction told in an answer retracts the claim for the
next turns (past_claims.extract), so it is never told twice.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from engine.agents.loop import past_claims
from engine.agents.loop.claim_words import CONTRADICTS, CORRECTED, NEGATED, STATE_WORDS, STRONG_CORRECTION
from engine.core.i18n import localized, mark, msg

logger = logging.getLogger(__name__)

MAX_NOTED = 3
NOTE = ("[System note] A correction is owed. In an earlier answer of this chat you wrote: {items}. Correct it openly "
        "at the start of your answer, in the person's language (in Italian: \"Ti devo una correzione: ...\"): say what "
        "you wrote and quote what the result shows; do not guess why. If it may have been true then and changed "
        "since, say that it no longer holds.")
ITEM = "\"{sentence}\" - but the result of {tool} shows: \"{quote}\""
CLOSING = mark("I owe you a correction: earlier I wrote \"{claim}\", but the result of {tool} shows: \"{evidence}\".")
SENTENCE = re.compile(r"(?<=[.!?;:])\s+|\n+")


@dataclass(frozen=True, slots=True)
class Correction:
    claim: past_claims.Claim
    evidence: Any                 # claim_evidence.Evidence

    @property
    def key(self) -> tuple[str, str, str]:
        return self.claim.kind, self.claim.type, self.claim.target


def enabled(loop: Any) -> bool:
    """A chat turn with the person (not coding, not a delegated run) and agent.verified_results on."""
    config = getattr(loop, "_config", None)
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(config, "stream_to_user", False) and not getattr(config, "coding", False)
                and getattr(agent, "verified_results", True) is True)


# --------------------------------------------------------------------------- #
# The matcher
# --------------------------------------------------------------------------- #

def contradicted(claims: tuple[past_claims.Claim, ...] | list, found: list) -> list[Correction]:
    """The claims the evidence contradicts: same type, same target, an opposite state or another number."""
    hits: dict[tuple[str, str, str], Correction] = {}
    for item in found:
        for claim in claims:
            if claim.type != item.type or not past_claims.same_target(claim.type, claim.target, item.target):
                continue
            if claim.kind == "count":
                wrong = item.state == "count" and item.value and item.value != claim.value
            else:
                wrong = item.state in CONTRADICTS.get(claim.kind, ())
            if wrong:
                hits.setdefault((claim.kind, claim.type, claim.target), Correction(claim, item))
    return list(hits.values())


def _owed(loop: Any) -> list[Correction]:
    return loop.__dict__.setdefault("_corrections_owed", [])


def after_call(loop: Any, call: dict, result: Any) -> None:
    """One tool result checked against the earlier claims (module docstring). Never raises into the turn."""
    if not enabled(loop):
        return
    claims = past_claims.of_loop(loop)
    if not claims:
        return
    from engine.agents.loop import claim_evidence

    owed = _owed(loop)
    known = {item.key for item in owed}
    try:
        text = claim_evidence.haystack(call, result)
        if not any(past_claims.needle(claim.type, claim.target) in text for claim in claims):
            return
        found = claim_evidence.evidence(loop, call, result)
    except Exception as exc:                             # a help: never a reason to fail the turn
        logger.debug("Self-correction: the result was not read: %s", exc)
        return
    fresh = [hit for hit in contradicted(claims, found) if hit.key not in known]
    fresh = fresh[:max(0, MAX_NOTED - len(owed))]
    if not fresh:
        return
    owed.extend(fresh)
    loop.add_note(note(fresh))
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("self_correction", "; ".join(f"{hit.claim.kind} {hit.claim.shown}: {hit.evidence.quote[:60]}"
                                                 for hit in fresh), problem=True)


def note(hits: list[Correction]) -> str:
    return NOTE.format(items="; ".join(ITEM.format(sentence=hit.claim.sentence, tool=hit.evidence.tool,
                                                   quote=hit.evidence.quote) for hit in hits))


# --------------------------------------------------------------------------- #
# The final answer
# --------------------------------------------------------------------------- #

def corrects(text: str, hit: Correction) -> bool:
    """The answer corrects the claim: a plain correction, or the target named with a word of its state."""
    if STRONG_CORRECTION.search(text or ""):
        return True
    mention = past_claims.needle(hit.claim.type, hit.claim.target)
    for sentence in SENTENCE.split(text or ""):
        lowered = sentence.lower()
        if (mention in lowered or hit.claim.shown.lower() in lowered) and (
                CORRECTED.search(sentence) or NEGATED.search(sentence) or STATE_WORDS.search(sentence)
                or (hit.evidence.value and hit.evidence.value in sentence)):
            return True
    return False


def owed(loop: Any, text: str) -> list[Correction]:
    """The corrections of this turn the answer does not make (told ones are kept out of the next calls)."""
    return [hit for hit in loop.__dict__.get("_corrections_owed", ())
            if hit.key not in loop.__dict__.get("_corrections_told", set()) and not corrects(text, hit)]


def closing(loop: Any, text: str, hits: list[Correction]) -> str:
    """The answer with one line per correction it did not make, in the person's language, quoting both sides."""
    language = getattr(getattr(loop, "_ctx", None), "language", "") or ""
    lines = [localized(msg(CLOSING, claim=hit.claim.sentence, tool=hit.evidence.tool, evidence=hit.evidence.quote),
                       language) for hit in hits]
    loop.__dict__.setdefault("_corrections_told", set()).update(hit.key for hit in hits)
    body = "\n\n".join(lines)
    return f"{text.rstrip()}\n\n{body}" if (text or "").strip() else body


__all__ = ["CLOSING", "Correction", "after_call", "closing", "contradicted", "corrects", "enabled", "note", "owed"]
