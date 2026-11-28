"""
What the person's words say about TALKING of something (TODO_PERSONALITY R15.13 and R15.10; read by the self's
person_questions.py, setting personality.inquiry.person, and humour.py, setting personality.humour, both OFF by
default). Presence owns the reading of the user's words: this module is pure (no I/O beyond the catalogs, no model,
nothing of the text kept) and says only whether a message carries one of two cues:

  declined(text)   they would rather not talk about it ("I'd rather not talk about it", "preferisco non parlarne",
                   "не хочу об этом говорить", "その話はしたくない"): a question of the self about it is dropped for good
  sensitive(text)  a heavy topic is on the table (illness, a hospital, a death and its anniversary or the things left,
                   a job lost, a separation, debts, a pregnancy...): no personal question and no humour (the stakes
                   are not low)

SCIENCE
  Social penetration (Altman & Taylor 1973): a person regulates how far and how fast others enter their private
  layers; a refusal to talk is a boundary to respect, not an obstacle (Petronio 2002, communication privacy
  management: the owner of private information sets its rules). Benign violation (McGraw & Warren 2010): humour fails
  and hurts when the violation is not benign, as with illness, death or a loss. ESTABLISHED as frameworks; the lists
  below are ours.

WHAT IS OURS: one marked English list per cue with its translations in the 8 catalogs (presence/cue_words.py
syntax); a lower bound (a missed phrase means only that the self falls back on its other rules: the upset cue, the
person's distress, R15.5's reading), checked against everyday sentences per language
(tests/unit/domains/everyday/presence/test_talk_words.py). Idioms are left out on purpose ("dead tired", "stanco
morto", "累死了", "がんばる" contains "がん"); a heavy word used lightly ("my phone died") only means no question and
no humour that turn: an error on the side of caution.
"""

from __future__ import annotations

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words

DECLINE = mark("i'd rather not talk about it|i would rather not talk about it|i'd rather not talk about that|"
               "i don't want to talk about it|i dont want to talk about it|i don't want to talk about that|"
               "i don't feel like talking about it|i dont feel like talking about it|let's not talk about it|"
               "lets not talk about it|let's talk about something else|can we talk about something else|"
               "can we change the subject|change the subject|i'd rather not say|i prefer not to say|"
               "i'd rather not get into it|that's private|it's private|that's personal|none of your business|"
               "i don't want to go into it|i'd rather keep it to myself|drop it")
SENSITIVE = mark("hospital|surgery|illness|i'm sick|i am sick|i'm ill|i am ill|fell ill|got sick|disease|cancer|"
                 "tumour|tumor|chemo*|diagnosis|diagnosed|therapy|therapist|depression|depressed|panic attack|funeral|"
                 "died|death|passed away|lost my job|got fired|been fired|laid off|divorce|divorced|broke up|break up|"
                 "breakup|separated|debt|debts|bankrupt|pregnant|pregnancy|miscarriage|abortion|suicide|self-harm|"
                 "doctor|medicine|medication|pills|allergy|allergic|a year ago today|a year since|since she died|"
                 "since he died|no longer with us|not with us anymore|her things|his things|cemetery|grave|"
                 "nothing more to be done|nothing more can be done|put to sleep")


def declined(text: str) -> bool:
    """They say they would rather not talk about it (see the module docstring)."""
    return cue_words.search(DECLINE, text)


def sensitive(text: str) -> bool:
    """A heavy topic is in the message (see the module docstring)."""
    return cue_words.search(SENSITIVE, text)


__all__ = ["DECLINE", "SENSITIVE", "declined", "sensitive"]
