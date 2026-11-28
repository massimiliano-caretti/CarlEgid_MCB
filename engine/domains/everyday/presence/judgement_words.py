"""
What the person's words say about BLAME (TODO_PERSONALITY R16.9; the self's side, the judgement, is
engine/assistant/personality/judgement.py, setting personality.intention_judgement, OFF by default). Presence owns the
reading of the user's words: this module is pure (no I/O beyond the catalogs, no model, nothing of the text kept) and
only says which of three things the message says in so many words; the self weighs them.

  read(text) -> {"skipped", "excused", "self_blame"}  (booleans)
      skipped     they say the self did not check what it could have checked ("you didn't even check", "non hai
                  controllato", "du hättest nachsehen sollen", "確認しなかった"): a FORESEEABLE error of its own
      excused     they say it was not the self's fault ("not your fault", "non è colpa tua", "不是你的错")
      self_blame  they blame THEMSELVES ("it's my fault", "è colpa mia", "我的错"); a negation right before the phrase
                  cancels it ("it's not my fault", "non è colpa mia"; Chinese 不 / 没 in the two characters before
                  it, Japanese じゃない / ではない right after it)
  Whether what THEY did was intentional or accidental is R16.2's reader (lasting_guesses.marks), not repeated here.

SCIENCE
  Blame is judged along a path: an event, the agent's causal role, whether it was intentional, and for an unintended
  outcome whether the agent could and should have prevented it (Malle, Guglielmo & Monroe 2014, the Path Model of
  Blame). ESTABLISHED as a model of ordinary blame. What people SAY about a check that was not done, or about whose
  fault it was, is direct evidence of their own judgement. The lists below are ours.

WHAT IS OURS: one marked English list per kind with its translations in the 8 catalogs (presence/cue_words.py
syntax); a lower bound (a missed phrase only means the self judges the error as before), checked against everyday
sentences per language (tests/unit/domains/everyday/presence/test_judgement_words.py).
"""

from __future__ import annotations

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words, person_reading

SKIPPED = mark("you didn't check|you didnt check|you did not check|you never checked|you didn't even check|"
               "did you even check|you should have checked|you could have checked|you didn't verify|"
               "you did not verify|you should have verified|you didn't look it up|you should have looked it up|"
               "without checking|without even checking|you didn't test it|you should have tested it")
EXCUSED = mark("not your fault|wasn't your fault|isn't your fault|wasnt your fault|isnt your fault|"
               "you couldn't have known|you could not have known|you couldnt have known|"
               "nothing you could have done|don't blame yourself|dont blame yourself")
SELF_BLAME = mark("my fault|i'm to blame|im to blame|i am to blame|i blame myself|because of me|"
                  "i'm the one to blame|i should have known better")
KINDS = {"skipped": SKIPPED, "excused": EXCUSED, "self_blame": SELF_BLAME}
CJK_NEGATION = ("不", "没", "沒", "别", "別")                     # right before a Chinese phrase
JA_NEGATED_AFTER = ("じゃない", "じゃな", "ではない", "ではな")      # right after a Japanese phrase


def _negated(sentence: str, start: int, end: int) -> bool:
    before, after = sentence[:start], sentence[end:].lstrip()
    return bool(person_reading.NEGATED.search(before)) or any(char in CJK_NEGATION for char in before.rstrip()[-2:]) \
        or after.startswith(JA_NEGATED_AFTER)


def _said(key: str, sentence: str, negatable: bool) -> bool:
    return any(not (negatable and _negated(sentence, match.start(), match.end()))
               for match in cue_words.pattern(key).finditer(sentence))


def read(text: str) -> dict[str, bool]:
    """Which of the three the message says (see the module docstring); only self_blame can be negated."""
    parts = person_reading.sentences(text) or [str(text or "")]
    return {kind: any(_said(key, sentence, kind == "self_blame") for sentence in parts) for kind, key in KINDS.items()}


__all__ = ["read", "SKIPPED", "EXCUSED", "SELF_BLAME", "KINDS"]
