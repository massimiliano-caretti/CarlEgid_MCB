"""
A correction of the audience after the turn (SG-10): it holds for that piece and its revisions only, so the
correction learner proposes nothing for it ("è per i clienti, non per il team" is not a rule). Said to last ("sempre",
"d'ora in poi", "ricorda"), it is PROPOSED as a rule through the learner's own confirm path (the Save / Edit / Dismiss
card of memory/proposals.py), never saved silently: the same way as memory/label_meanings.py. With
memory.implicit_corrections off the learner keeps the message as before.
"""

from __future__ import annotations

from engine.agents.intent.written_for.cues import RULE
from engine.agents.intent.written_for.detect import WrittenFor
from engine.core.i18n import localized, msg

REASON = "the user corrected the audience of a piece for others and wants it to last"


def wording(found: WrittenFor) -> str:
    """The rule proposed, in the person's language."""
    return localized(msg(RULE, audience=found.audience), found.language)


async def propose(learner, conversation_id: str, user_text: str, found: WrittenFor | None, emit,
                  user_id: str | None) -> bool:
    """True: the message was this turn's audience correction (handled here: proposed when standing); False: the
    learner reads it as before."""
    from engine.memory import correction_learner as learning

    if found is None or found.mode != "correction":
        return False
    if not found.standing:
        return True                                       # for this piece only: no rule, no proposal
    if learning.implicit_mode(learner.services) == "off":
        return False
    text = learning.clean_user_text(user_text)
    job = learning._Job(conversation_id, user_id, learning.CorrectionSignal("implicit", REASON, text[:400]), text,
                        "", "", None, "")
    proposal = learner._create_proposal(job, wording(found), "", "", "")
    await learner._show_proposal(conversation_id, proposal, emit)
    return True


__all__ = ["REASON", "propose", "wording"]
