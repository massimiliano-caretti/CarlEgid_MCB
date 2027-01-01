"""
A rule recognised BEFORE the answer, so the answer itself can say "ok, I'm saving this as a rule".

The learner used to look at the user's message only after the turn: the model never knew a rule had been saved, and
the user saw a toast but never heard it from the assistant. Now, at the start of the turn (no model call):

  strong explicit marker ("from now on...", "d'ora in poi", "never use X")
      -> the provisional rule is saved at once (the "Learned: ..." toast with Undo is shown) and the turn note tells
         the model it IS saved, with its wording: the model confirms it in one short line and applies it from this
         answer on. After the turn the learner rewrites it in the background as before (rule + Why + How to apply);
         a rule the model already confirmed to the user is reworded, never silently dropped (Undo stays the user's).
         The chat's sub-agents at work get it in their inbox (forward.py).
  "remember that..." (needs judgement)
      -> the note asks the model to decide: a lasting rule or fact is saved with `remember` and confirmed in one line;
         a request about this task only is not saved.
  anything else -> no note: the after-turn path is unchanged (proposals for implicit corrections).
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.memory.correction_learner.common import DURABLE_WEAK_MARKERS, logger
from engine.memory.correction_learner.forward import forward, with_count
from engine.memory.correction_learner.rules import feedback_content, save_feedback
from engine.memory.correction_learner.signals import detect_correction, heuristic_rule

# --------------------------------------------------------------------------- #
# The turn notes
# --------------------------------------------------------------------------- #

SAVED_NOTE = """## Rule saved just now
The user's message states a lasting rule about how you work. It is ALREADY saved in your long-term memory as:
"{rule}"
Apply it from this answer on. Confirm it in ONE short line in the user's language, in your own words (e.g. "Ok, I'm
saving this as a rule: ..."), then do what they asked. Do not ask whether to save it: the interface offers Undo."""

JUDGE_NOTE = """## Something to remember?
The user may be asking you to remember something: "{sentence}"
If it is a LASTING rule about how you work (type feedback) or a stable fact about them or their projects, save it now
with remember and confirm it in one short line ("Ok, I'll remember that: ..."). If it only concerns the current task,
do not save it and do not mention memory."""


@dataclass
class EarlyRule:
    """A rule saved before the answer: the after-turn step refines this memory instead of saving another one."""
    sentence: str
    memory_id: str
    previous: dict | None


# --------------------------------------------------------------------------- #
# Before the answer
# --------------------------------------------------------------------------- #

async def before_answer(learner, conversation_id: str, user_text: str, emit, user_id: str | None,
                        can_remember: bool) -> str:
    """The turn note about a rule in the user's message ("" = none); a strong rule is saved here."""
    from engine.agents.modes.plan_mode import APPROVED_PLAN_PREFIX

    if user_text.startswith(APPROVED_PLAN_PREFIX[:30]):
        return ""
    signal = detect_correction(user_text)
    if signal is None or signal.kind != "explicit":
        return ""
    if not signal.strong:                                       # "remember that...", never a question
        weak = any(p.search(signal.sentence) for p in DURABLE_WEAK_MARKERS)
        asked = signal.sentence.rstrip().endswith(("?", "？"))
        return JUDGE_NOTE.format(sentence=signal.sentence[:300]) if can_remember and weak and not asked else ""
    rule = heuristic_rule(signal.sentence)
    try:
        learned = await save_feedback(learner.services.long_term_memory, rule, feedback_content(rule), user_id,
                                      conversation_id)
    except Exception as exc:                                    # a help: the after-turn path still learns it
        logger.warning("Rule not saved before the answer: %s", exc)
        return ""
    learner.early[conversation_id] = EarlyRule(signal.sentence, learned.memory["id"], learned.previous)
    count = forward(conversation_id, user_id, learned.memory.get("description") or rule)   # the agents at work too
    await emit(with_count(learned.notice(conversation_id), count))
    return SAVED_NOTE.format(rule=learned.memory.get("description") or rule)


def take_early(learner, conversation_id: str, sentence: str) -> EarlyRule | None:
    """The rule saved before this turn's answer for this sentence (taken once)."""
    early = learner.early.pop(conversation_id, None)
    return early if early is not None and early.sentence == sentence else None
