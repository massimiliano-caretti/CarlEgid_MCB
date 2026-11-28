"""
The support a person seeks, read from their words (TODO_PERSONALITY R15.6; the self's side, the plan, is
engine/assistant/personality/support_planner.py, setting personality.support_planner, OFF by default). Presence owns
the reading of the user's words: this module is pure (no I/O beyond the catalogs, no model, nothing of the text kept)
and only says WHICH kinds of support the message asks for in so many words; the self decides the strategy.

  sought_of(text) -> {"advice", "no_advice", "esteem", "tangible"}  (booleans)
      advice      they ASK for advice or an opinion on what to do ("what should I do?", "che faccio?", "どうしたらいい")
      no_advice   they say they want to be heard, not advised ("I just need to vent", "non voglio consigli")
      esteem      they run themselves down ("I'm useless", "sono un fallito", "我真没用"); a negation right before
                  the phrase cancels it ("non sono stupido")
      tangible    they ask for a concrete thing done ("can you remind me to...", "mi aiuti a scrivere...")
  Emotional support has no list of its own: the self reads it from the person's distress (tone.py's words and R15.5's
  appraisal of what happened to them).

SCIENCE
  Social support behaviour codes (Cutrona & Suhr 1992): informational, emotional, esteem, network and tangible support;
  support that does not match what the person seeks (advice to someone who wants to be heard) is felt as unhelpful
  (optimal matching, Cutrona 1990). ESTABLISHED as a framework; the lists below are ours.

WHAT IS OURS: one marked English list per kind with its translations in the 8 catalogs (presence/cue_words.py
syntax); a lower bound (a missed phrase means only that the self falls back on the person's distress), checked
against everyday sentences per language (tests/unit/domains/everyday/presence/test_support_words.py).
"""

from __future__ import annotations

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words, person_reading

ADVICE = mark("what should i do|what do i do|what would you do|what would you do in my place|what do you suggest|"
              "what would you suggest|what do you advise|what do you recommend|any advice|any suggestions|any tips|"
              "give me some advice|give me advice|i need advice|i need some advice|i need your advice|advise me|"
              "should i|do you think i should|how should i|tell me what to do|help me decide|what can i do|"
              "what are my options")
NO_ADVICE = mark("don't want advice|dont want advice|do not want advice|no advice|not looking for advice|"
                 "don't need advice|i just need to vent|i need to vent|just need to vent|let me vent|"
                 "i just want to vent|just venting|just listen|only listen|i just need someone to listen|"
                 "i just need to talk|i need to talk|get this off my chest|don't tell me what to do|don't try to fix")
ESTEEM = mark("i'm (so) useless|im (so) useless|i am (so) useless|i'm (so) stupid|im (so) stupid|i am (so) stupid|"
              "i'm (such) an idiot|im (such) an idiot|i'm (such) a failure|im (such) a failure|i am (such) a failure|"
              "i'm not good enough|im not good enough|"
              "i'm worthless|im worthless|i'm a loser|im a loser|i can't do anything right|i cant do anything right|"
              "i never do anything right|i always mess (everything) up|i ruin everything|i'm not smart enough|"
              "i'm so dumb|im so dumb|am i stupid|am i an idiot|am i a failure|am i good enough|am i useless|"
              "i feel useless|i feel stupid|i feel like a failure|i'm good for nothing|i'm pathetic|i hate myself")
TANGIBLE = mark("can you help me|could you help me|would you help me|help me with|help me to|can you do|could you do|"
                "can you write|could you write|can you remind me|could you remind me|remind me to|remind me about|"
                "can you find|could you find|can you look up|can you check|could you check|can you book|"
                "can you send|can you prepare|could you prepare|can you take care of|do it for me")
KINDS = {"advice": ADVICE, "no_advice": NO_ADVICE, "esteem": ESTEEM, "tangible": TANGIBLE}
NEGATABLE = ("advice", "esteem", "tangible")     # "no_advice" is a negative statement already


def _said(key: str, sentence: str, negatable: bool) -> bool:
    """A phrase of the list in the sentence that no negation right before it cancels (person_reading.NEGATED)."""
    return any(not (negatable and person_reading.NEGATED.search(sentence[:match.start()]))
               for match in cue_words.pattern(key).finditer(sentence))


def sought_of(text: str) -> dict[str, bool]:
    """Which kinds of support the message asks for in so many words (see the module docstring)."""
    parts = person_reading.sentences(text) or [str(text or "")]
    return {kind: any(_said(key, sentence, kind in NEGATABLE) for sentence in parts) for kind, key in KINDS.items()}


__all__ = ["sought_of", "ADVICE", "NO_ADVICE", "ESTEEM", "TANGIBLE", "KINDS"]
