"""
The causes of a person's feelings as their words tell them (TODO_PERSONALITY R16.6, the Pons components applied to the
person; the self's side, the understanding and its line, is engine/assistant/personality/emotion_understanding.py,
setting personality.emotion_understanding, OFF by default). Presence owns the reading of the user's words: this module
is pure (no I/O beyond the catalogs, no model, nothing of the text kept) and only says WHAT the message tells in so
many words; the self relates it to the conversation (a wish told earlier, a fact that changed, a topic that weighed on
them before) and decides what to tell the model.

  causes_of(text) -> {"desire", "reminder", "calm", "mixed", "belief", "fear", "good", "bad", "loss"}
      desire     "met" ("just what I wanted", "finalmente ce l'ho fatta") | "missed" ("I was really hoping",
                 "ci tenevo tanto") | "" -- a desire got or missed in so many words (Pons III)
      reminder   something reminded them of a past event ("reminds me of", "oggi fa un anno che") (Pons V)
      calm       words that say it is fine ("I'm fine", "fa niente", "没事"); a negation right before cancels it
                 ("non sto bene" is not calm) (Pons VII, hiding: the self needs a cue that says otherwise)
      mixed      two feelings at once in so many words ("bittersweet", "agrodolce", "五味杂陈") (Pons VIII)
      belief     a feeling resting on what they believe ("I'm sure that", "sono convinto che") (Pons IV)
      fear       a worry resting on what they believe ("I'm afraid that", "temo che") (Pons IV)
      good, bad  how many sentences report an outcome that went well / badly (person_reading's lists; a good phrase
                 inside a bad one or right after a negation does not count); loss: one of them is a loss
  wish_of(sentence) -> +1 | -1 | 0: a sentence telling a wish ("I hope", "spero che") or a wish that something does
      not happen ("I hope not", "spero che non", a negation after the wish words); stripped(sentence) without its
      wish words and negations (what is wished is what is left).
  negated_at(sentence, start): a negation before that point (Latin / Cyrillic: within NEAR_WORDS words; Chinese /
      Japanese: anywhere in the sentence, their negation follows the verb in Japanese).
Questions are not reports: a sentence ending in "?" is skipped (as person_reading.outcome_of does).

SCIENCE
  The Test of Emotion Comprehension (Pons, Harris & de Rosnay 2004; Pons & Harris 2005): nine components of how
  children come to understand emotions -- recognition, external causes, desire, belief, reminder, regulation, hiding,
  mixed feelings, morality; desire-based emotions are understood before belief-based ones, hidden and mixed feelings
  last. Harris 1989 (Children and Emotion): a feeling follows what the person wants and believes, not the event
  itself. ESTABLISHED as a developmental account.

WHAT IS OURS: one marked English list per cue with its translations in the 8 catalogs (presence/cue_words.py syntax);
a lower bound (a missed phrase means only that nothing is added), checked against everyday sentences that are NOT the
cue, per language (tests/unit/domains/everyday/presence/test_emotion_causes.py).
"""

from __future__ import annotations

import re

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words, person_reading

DESIRE_MET = mark("got what i wanted|just what i wanted|exactly what i wanted|what i always wanted|"
                  "what i've always wanted|my wish came true|a dream come true|my dream came true|"
                  "it finally happened|i finally got it|i finally made it|at last i got it")
DESIRE_MISSED = mark("i really wanted|i so wanted|i was really hoping|i was hoping|i had hoped|i'd hoped|"
                     "i was looking forward to|i'd been looking forward to|i was counting on|not what i wanted|"
                     "not what i hoped|i wish it had|i wish it hadn't")
WISH = mark("i hope|i really hope|i'm hoping|im hoping|hopefully|fingers crossed|i can't wait|i cant wait|"
            "i'd love to|i would love to|i wish|let's hope")
WISH_NOT = mark("i hope not|i hope it doesn't|i hope it won't|i hope they don't|i hope they won't|i hope he doesn't|"
                "i hope she doesn't|i don't want|i dont want|i do not want|i'd hate|i would hate|i'm dreading|"
                "im dreading")
REMINDER = mark("reminds me of|reminded me of|made me think of|brings back memories|brought back memories|"
                "brings it all back|a year ago today|years ago today|it's been a year since|its been a year since|"
                "a year since|would have turned|would have been his birthday|would have been her birthday|"
                "the anniversary of|every time i see|whenever i see|every time i hear|whenever i hear")
CALM = mark("i'm fine|im fine|i am fine|i'm ok|im ok|i'm okay|im okay|it's fine|its fine|it's ok|its ok|it's okay|"
            "all good|whatever|never mind|nevermind|it doesn't matter|doesn't matter|it's nothing|"
            "don't worry about me|dont worry about me|i don't care|i dont care")
MIXED = mark("bittersweet|mixed feelings|mixed emotions|happy and sad|happy but sad|sad but happy|"
             "excited but nervous|excited and nervous|nervous but excited|excited but scared|laugh or cry|"
             "i'm torn|im torn")
BELIEF = mark("i'm sure that|im sure that|i'm convinced|im convinced|i am convinced|i think that|i believe that|"
              "i have a feeling that|i have the feeling that|i suspect that|i bet that")
FEAR = mark("i'm afraid that|im afraid that|i fear that|i'm worried that|im worried that|i'm scared that|"
            "im scared that")
NEGATABLE = {"desire_met": DESIRE_MET, "calm": CALM, "mixed": MIXED, "belief": BELIEF, "fear": FEAR}
QUESTION_END = person_reading.QUESTION_END
NEAR_WORDS = 3
UNSPACED = re.compile(r"[⺀-鿿぀-ヿ]")
CJK_NEGATION = re.compile(r"没有|没|不|未|ない|なかった|ません")
# A negation AFTER the phrase: Japanese ("大丈夫じゃない": not fine), and after a wish ("I hope it's NOT cancelled",
# "spero che NON annullino", "ojalá NO llueva", "ich hoffe, dass es NICHT", "希望不要"): grammar, kept in code
NEGATED_AFTER = re.compile(r"^\s*(?:じゃない|ではない|じゃなかった|ではなかった|ではありません)")
CLAUSE_END = re.compile(r"[,，、;；:：]")
NEGATION = re.compile(r"(?<!\w)(?:not|never|non|pas|no|nunca|nicht|nie|kein\w*|não|nao|не|ни)(?!\w)|n['’]t(?!\w)|"
                      r"不|没|别|ない|ません", re.IGNORECASE)


def sentences(text: str) -> list[str]:
    """The reported sentences of a message (questions skipped)."""
    return [part for part in person_reading.sentences(text) if not part.endswith(QUESTION_END)]


def negated_at(sentence: str, start: int) -> bool:
    """A negation before `start` (Latin / Cyrillic: within the NEAR_WORDS words before it, "didn't cancel", "wurde
    nicht abgesagt"; Chinese / Japanese: anywhere in the sentence, Japanese negates after the verb)."""
    if UNSPACED.search(sentence):
        return bool(CJK_NEGATION.search(sentence))
    return bool(NEGATION.search(" ".join(sentence[:start].split()[-NEAR_WORDS:])))


def _said(key: str, sentence: str, negatable: bool = True) -> bool:
    """A phrase of the list in the sentence that no negation right before (Japanese: right after) it cancels."""
    return any(not (negatable and (person_reading.NEGATED.search(sentence[:match.start()])
                                   or NEGATED_AFTER.search(sentence[match.end():])))
               for match in cue_words.pattern(key).finditer(sentence))


def causes_of(text: str) -> dict:
    """What the message tells of the causes of their feelings (see the module docstring); never its words."""
    parts = sentences(text)
    found: dict = {name: any(_said(key, sentence) for sentence in parts) for name, key in NEGATABLE.items()}
    missed = any(_said(DESIRE_MISSED, sentence, False) for sentence in parts)
    found["reminder"] = any(_said(REMINDER, sentence, False) for sentence in parts)
    good = bad = 0
    loss = False
    for sentence in parts:
        lost = _said(person_reading.LOSS, sentence)
        spans = [match.span() for key in (person_reading.LOSS, person_reading.OUTCOME_BAD)
                 for match in cue_words.pattern(key).finditer(sentence)
                 if not person_reading.NEGATED.search(sentence[:match.start()])]
        if spans:
            bad, loss = bad + 1, loss or lost
        if any(not person_reading.NEGATED.search(sentence[:match.start()])
               and not any(start <= match.start() < end for start, end in spans)
               for match in cue_words.pattern(person_reading.OUTCOME_GOOD).finditer(sentence)):
            good += 1                                      # a good outcome apart from the bad one ("passed, but...")
    met = found.pop("desire_met") or (missed and good > 0 and not bad)
    found["desire"] = "met" if met else "missed" if missed else ""
    return {**found, "good": good, "bad": bad, "loss": loss}


def wish_of(sentence: str) -> int:
    """+1: they wish it ("I hope", "spero"); -1: they wish it does NOT happen ("I hope not", "spero che non": a
    WISH_NOT phrase, or a negation after the wish words); 0: no wish."""
    if cue_words.search(WISH_NOT, sentence):
        return -1
    match = cue_words.pattern(WISH).search(sentence)
    if match is None:
        return 0
    return -1 if NEGATION.search(wished(sentence[match.end():])) else 1


def wished(rest: str) -> str:
    """The clause after the wish words ("I hope, that it's not..." -> "that it's not..."), up to the next comma:
    "spero che annullino la partita, non ho voglia di giocare" wishes the match cancelled."""
    return CLAUSE_END.split(rest.lstrip(" \t,，、"), maxsplit=1)[0]


def stripped(sentence: str) -> str:
    """The sentence without its wish words and negations (what is wished is what is left)."""
    return NEGATION.sub(" ", cue_words.pattern(WISH).sub(" ", cue_words.pattern(WISH_NOT).sub(" ", sentence)))


__all__ = ["causes_of", "wish_of", "stripped", "negated_at", "sentences", "DESIRE_MET", "DESIRE_MISSED", "WISH",
           "WISH_NOT", "REMINDER", "CALM", "MIXED", "BELIEF", "FEAR"]
