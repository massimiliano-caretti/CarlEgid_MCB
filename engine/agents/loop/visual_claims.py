"""
A final answer that describes a picture, a video, a page or a document of the turn beyond what the visual check saw
(agent.visual_claims_check, a repair: on). One withdrawal and rewrite in the final_rewrites chain, rules only, no model
call.

Live 2026-11-25: a flat grey picture was told as "diverse montagne... ombreggiature, nebbia"; an almost blank one,
never looked at, as "luna con alone, stelle, nevicata in corso, abeti... due catene montuose", read from the code.
Live 2026-12-18: a 3D video where a horse walks, then grazes, was told as "the horse runs".

The turn's visual state (visual_check.py) says what was seen. The answer's prose (code removed) names CONCEPTS
(visual_words.py: a mountain, the moon, stars, fog, shading... in nine languages):
  - every picture of the turn went unseen and the answer names any of them without saying it was not looked at
    (NOT_SEEN_SAID): withdrawn, the note asks to say it was not looked at and what it was made to show only;
  - pictures were seen and the answer names concepts that no look's description holds: withdrawn when there are at
    least MIN_UNSEEN of them, or one with a look that scored below visual_check_min_score, or one MOTION (running,
    walking, grazing...) after a look at a video; the note lists them and gives back what the checks saw. A video's
    look counts what happens too, and its subject only when it was seen in a frame ("no horse is visible" names a
    horse: never a horse seen).
Never in coding turns' reports of the code itself (only the prose is read), never twice a turn. A closing answer at the
step or time limit has no rewrite left: cleaned() removes its sentences that tell what no look saw (turn_notices.py).
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.loop.visual_words import MOTIONS, affirmed, concepts, prose

MIN_UNSEEN = 2
# Multilingual model-output data: the answer says the picture was not looked at (it, en, fr, es, de, pt, ru, zh, ja)
NOT_SEEN_SAID = re.compile(
    r"non\s+(?:l'|la\s+|lo\s+)?(?:ho|abbiamo)\s+(?:ancora\s+)?(?:vist|guardat|controllat|potut[oa]\s+(?:vedere|guardare|"
    r"controllare))|non\s+ho\s+potuto\s+(?:vederl|guardarl|controllarl)|senza\s+(?:averla\s+)?(?:vederl|guardarl|vista)|"
    r"not\s+(?:been\s+)?(?:looked\s+at|seen|checked)|(?:haven't|have\s+not|couldn't|could\s+not|didn't|did\s+not)\s+"
    r"(?:yet\s+)?(?:look|see|check|view)|without\s+(?:looking|seeing)|"
    r"pas\s+(?:pu\s+)?(?:la\s+)?(?:vu|regard|vérifi)|sans\s+la\s+voir|no\s+(?:la\s+)?(?:he|pude)\s+(?:visto|ver|mirar|"
    r"revisar)|sin\s+verla|nicht\s+(?:an)?ge(?:sehen|prüft)|ohne\s+es\s+zu\s+sehen|não\s+(?:a\s+)?(?:vi|pude\s+ver|"
    r"verifiquei)|sem\s+vê-la|не\s+(?:смог\s+)?(?:посмотре|видел|провери)|没(?:有)?(?:看|检查)|見ていません|確認していません",
    re.IGNORECASE)
UNSEEN_NOTE = (
    "[System note] Your answer tells what {what} shows ({claimed}), but it was NOT looked at in this turn: nobody "
    "knows what it shows. Write the answer again saying plainly that you have not looked at it, and say only what it "
    "was made to show (the request, the code's intent), never as what it shows.")
CLAIM_NOTE = (
    "[System note] Your answer says {what} shows {claimed}, but the visual check of this turn did not see that. "
    "What it saw: {seen} Write the answer again describing ONLY what the check saw; if that is not what was asked, "
    "say so plainly and say what you will change.")


def _enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "visual_claims_check", True))


def _seen_concepts(look: Any) -> set[str]:
    """What a look saw, as concepts: its description and, for a video, what happens; a video's subject seen in no
    frame is not seen, whatever its description names ("no horse is visible" names a horse)."""
    seen = concepts(affirmed(f"{look.description}. {getattr(look, 'happens', '')}"))
    if getattr(look, "kind", "image") == "video" and not getattr(look, "subject_frames", None):
        seen -= concepts(getattr(look, "subject", ""))
    return seen


def _what(state: Any) -> str:
    kinds = {getattr(look, "kind", "image") for look in state.looks}
    return "the video" if kinds == {"video"} else "the picture" if kinds <= {"image"} else "what the turn made"


def unseen_claims(loop: Any, text: str) -> tuple[str, list[str], str]:
    """("unseen" | "seen" | "", the concepts the answer claims beyond the looks, the looks' descriptions)."""
    from engine.agents.loop.visual_check import state_of

    state = state_of(loop)
    if state is None or not (state.looks or state.unseen) or not _enabled(loop):
        return "", [], ""
    words = prose(text)
    claimed = concepts(affirmed(words))                 # "there is no moon" claims no moon
    if not claimed:
        return "", [], ""
    if not state.looks:
        return ("", [], "") if NOT_SEEN_SAID.search(words) else ("unseen", sorted(claimed), "")
    seen_text = " ".join(_told(look) for look in state.looks)
    extra = sorted(claimed - set().union(*(_seen_concepts(look) for look in state.looks)))
    from engine.agents.loop.visual_look import setting
    low = min(look.score for look in state.looks) < int(setting(loop, "visual_check_min_score", 4))
    moved = any(getattr(look, "kind", "") == "video" for look in state.looks) and MOTIONS & set(extra)
    if len(extra) >= MIN_UNSEEN or (extra and low) or moved:
        return "seen", extra, seen_text
    return "", [], ""


def _told(look: Any) -> str:
    """A look as the note gives it back: the description, and for a video the subject's frames and what happens."""
    text = look.description.rstrip(".") + "." if look.description else ""
    if getattr(look, "kind", "") == "video":
        frames = getattr(look, "subject_frames", [])
        subject = getattr(look, "subject", "") or "the subject"
        text += (f" {subject}: visible in frames {', '.join(map(str, frames))} of {len(look.frames)}." if frames
                 else f" {subject}: NOT visible in any of the {len(look.frames)} frames.")
        text += f" What happens: {look.happens.rstrip('.')}." if getattr(look, "happens", "") else ""
    return text.strip()


def note(loop: Any, text: str) -> str:
    """The rewrite note, or "" when the answer describes nothing the turn did not see."""
    from engine.agents.loop.visual_check import state_of

    kind, claimed, seen = unseen_claims(loop, text)
    if kind == "unseen":
        return UNSEEN_NOTE.format(what="what the turn made", claimed=", ".join(claimed))
    if kind == "seen":
        return CLAIM_NOTE.format(what=_what(state_of(loop)), claimed=", ".join(claimed), seen=seen.rstrip(".") + ".")
    return ""


# --------------------------------------------------------------------------- #
# The last resort of a closing answer (no rewrite left: the step or time limit)
# --------------------------------------------------------------------------- #

FENCE = re.compile(r"(```.*?(?:```|$))", re.DOTALL)
SENTENCE = re.compile(r"[^.!?\n。！？]+[.!?。！？]*[ \t]*\n?")


def cleaned(loop: Any, text: str) -> str:
    """A closing answer without the sentences that tell what no look saw (code kept); the text as it is otherwise."""
    kind, claimed, _ = unseen_claims(loop, text)
    if not kind:
        return text
    wanted = set(claimed)
    parts = []
    for part in FENCE.split(str(text or "")):
        if part.startswith("```"):
            parts.append(part)
            continue
        parts.append("".join(sentence for sentence in SENTENCE.findall(part) if not concepts(sentence) & wanted))
    result = "".join(parts).strip()
    if result and result != text.strip():
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("final_rewrite", "closing answer: sentences about an unseen picture removed", problem=True)
        return result
    return text


__all__ = ["MIN_UNSEEN", "NOT_SEEN_SAID", "unseen_claims", "note", "cleaned"]
