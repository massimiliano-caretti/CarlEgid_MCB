"""
Shared meanings that evolve (TODO_PERSONALITY R25.7; memory.label_meanings, off by default): when the user defines a
label of theirs ("by 'light version' I mean no tests and no docs", "per «versione leggera» intendo..."), the agreed
meaning is PROPOSED as a rule through the correction learner's own flow (Save / Edit / Dismiss: memory/proposals.py),
scoped to the open project when there is one, and saved only when the user confirms it. A later definition of the
same label is a revision: it becomes a new proposal, and on saving the long-term memory merges it with the older rule
(the newer wording wins: correction_learner.MERGE_SIMILARITY). No model call: the user's own words are the meaning.
Run by the post-turn hook BEFORE the correction learner (agents/chat/post_turn.py): a definition, or its revision
said as a correction ("no, by X I mean..."), is this; a strong explicit instruction ("from now on...") stays the
learner's. On such a turn the learner's queued notices wait for the next turn.

SCIENCE
  Conventions for referring are built and revised in interaction and are partner-specific (conceptual pacts: Brennan
  & Clark 1996; Hawkins et al. 2023, continual adaptation in reference games). ESTABLISHED. The patterns are OURS: a
  lower bound in the nine interface languages (a missed phrasing only means nothing is proposed); a label must be
  quoted, or introduced by "by X I mean" / "per X intendo" and their equivalents, so an ordinary sentence with
  "means" is never a definition.
"""

from __future__ import annotations

import re

LABEL = r"[\"'“‘«「『](?P<label>[^\"'”’»」』\n]{2,40})[\"'”’»」』]"
BARE = r"(?P<label>[^\W\d_][\w\-]*(?:\s+[\w\-]+){0,3}?)"           # "per versione leggera intendo": up to 4 words
MEANING = r"(?P<meaning>[^\s.!?\n。！？]+\s+[^.!?\n。！？]{2,160})"     # two words at least: "'x' means here" is no definition
DEFINITIONS = [re.compile(pattern, re.IGNORECASE) for pattern in (
    # English
    LABEL + r"\s+(?:means|stands for|is short for)\s*:?\s*" + MEANING,
    r"\bby\s+" + LABEL + r",?\s+i\s+mean\s*:?\s*" + MEANING,
    r"\bby\s+" + BARE + r",?\s+i\s+mean\s*:?\s*" + MEANING,
    r"\bwhen\s+i\s+say\s+" + LABEL + r",?\s+i\s+mean\s*:?\s*" + MEANING,
    # Italian
    LABEL + r"\s+(?:vuol dire|significa|sta per)\s*:?\s*" + MEANING,
    r"\bper\s+" + LABEL + r"\s+intendo\s*:?\s*" + MEANING,
    r"\bper\s+" + BARE + r",?\s+intendo\s*:?\s*" + MEANING,
    r"\bquando\s+dico\s+" + LABEL + r",?\s+intendo\s*:?\s*" + MEANING,
    # Spanish
    LABEL + r"\s+(?:significa|quiere decir)\s*:?\s*" + MEANING,
    r"\bcon\s+" + LABEL + r"\s+me\s+refiero\s+a\s*" + MEANING,
    # French
    LABEL + r"\s+(?:veut dire|signifie)\s*:?\s*" + MEANING,
    r"\bpar\s+" + LABEL + r",?\s+j'?entends\s*:?\s*" + MEANING,
    # German
    LABEL + r"\s+(?:bedeutet|heißt|heisst)\s*:?\s*" + MEANING,
    r"\bmit\s+" + LABEL + r"\s+meine\s+ich\s*:?\s*" + MEANING,
    # Portuguese
    LABEL + r"\s+(?:significa|quer dizer)\s*:?\s*" + MEANING,
    r"\bpor\s+" + LABEL + r",?\s+(?:eu\s+)?quero\s+dizer\s*:?\s*" + MEANING,
    # Russian
    LABEL + r"\s+(?:означает|значит)\s*:?\s*" + MEANING,
    r"\bпод\s+" + LABEL + r"\s+я\s+имею\s+в\s+виду\s*:?\s*" + MEANING,
    # Japanese
    LABEL + r"(?:とは|は)\s*" + r"(?P<meaning2>[^。！？\n]{2,80})(?:という意味|のこと)",
    # Chinese
    LABEL + r"\s*(?:是指|的意思是|意思是)\s*" + r"(?P<meaning3>[^。！？\n]{2,80})",
)]
MAX_LABEL, MAX_MEANING = 40, 160


def definition(text: str) -> tuple[str, str] | None:
    """(label, meaning) the user defined in `text`, or None (never in a question)."""
    for pattern in DEFINITIONS:
        found = pattern.search(text or "")
        if found and (text or "")[found.end():].lstrip()[:1] in ("?", "？"):
            continue
        if found:
            groups = found.groupdict()
            meaning = groups.get("meaning") or groups.get("meaning2") or groups.get("meaning3") or ""
            label, meaning = found.group("label").strip(), meaning.strip(" ,;:")
            if label and meaning:
                return label[:MAX_LABEL], meaning[:MAX_MEANING]
    return None


def wording(label: str, meaning: str, project_label: str) -> str:
    """The rule proposed: the label's agreed meaning, in the project when one is open."""
    where = f"In the project {project_label}, " if project_label else "With me, "
    return f"{where}\"{label}\" means: {meaning}."


async def propose(learner, conversation_id: str, user_text: str, emit, user_id: str | None,
                  project_root, project_label: str) -> bool:
    """A label the user defined -> its agreed meaning proposed (memory.label_meanings on); False: nothing done."""
    from engine.memory import correction_learner as cl

    services = learner.services
    if not getattr(services.settings.memory, "label_meanings", False) or cl.implicit_mode(services) == "off":
        return False
    try:
        from engine.assistant.scheduler.scheduler_service import AGENT_TASK_NOTE
    except Exception:                                       # pragma: no cover - optional component
        AGENT_TASK_NOTE = "[Scheduled task"
    if user_text.startswith(AGENT_TASK_NOTE[:30]):
        return False                                        # an automatic task defines nothing
    text = cl.clean_user_text(user_text)
    signal = cl.detect_correction(text)
    found = definition(text) if signal is None or not signal.strong else None
    if found is None:
        return False
    job = cl._Job(conversation_id, user_id, cl.CorrectionSignal("implicit", "the user defined what a label of theirs "
                                                                "means", found[0]), text, "", "", project_root,
                  project_label)
    proposal = learner._create_proposal(job, wording(*found, project_label if project_root else ""), "", "", "")
    await learner._show_proposal(conversation_id, proposal, emit)
    return True
