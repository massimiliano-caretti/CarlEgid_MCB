"""
The sides of a moral trade-off in the person's words (TODO_PERSONALITY R15.11; the self's side, the casebook and its
line, is engine/assistant/personality/moral_cases.py, setting personality.moral_cases, OFF by default). Presence owns
the reading of the user's words: this module is pure (no I/O beyond the catalogs, no model, nothing of the text kept)
and only says which SIDES of a known kind of dilemma the message names and whether the person ASKS what to do; the
self matches them against its casebook.

  read(text) -> {"asked": bool, "opinion": bool, "sides": [names]}
      asked     they ask what to do or whether something is right: support_words.ADVICE ("what should I do?", "che
                faccio?") or MORAL_ASK ("is it wrong to...", "è sbagliato se...", "как мне поступить")
      opinion   they ask what the self would do ("what would you do?", "tu cosa faresti?", "你会怎么做")
      sides     the concepts of SIDES named in the message, each a cue list: lie (being asked to say something false
                for someone), close (a friend, a brother, a partner...), found (money or a wallet found, too much
                change), need (short of money), credit (someone taking credit for their work), hardship (a divorce, an
                illness, a small child...), lend (asked to lend money), unpaid (not paid back), secret (a promise of
                confidence), danger (someone at risk of harm)

SCIENCE
  Casuistry reasons from paradigm cases: a new case is understood through the known kinds of case it resembles and
  the considerations that decided them (Jonsen & Toulmin 1988, The Abuse of Casuistry). ESTABLISHED as a method of
  practical ethics. The values at stake are named with Schwartz's basic values (Schwartz 1992; Schwartz et al. 2012).
  The lists below are ours: a lower bound, never a judgement of the person.

WHAT IS OURS: one marked English list per concept with its translations in the 8 catalogs (presence/cue_words.py
syntax); checked against everyday sentences per language (tests/unit/domains/everyday/presence/test_moral_words.py).
"""

from __future__ import annotations

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words, person_reading, support_words

MORAL_ASK = mark("is it wrong|would it be wrong|is it right|would it be right|is it fair|would it be fair|am i wrong|"
                 "would i be wrong|am i a bad person|is it ok to|is it okay to|how should i handle|"
                 "what's the right thing|what is the right thing")
OPINION = mark("what would you do|what would you do in my place|what would you do in my shoes|in my place|"
               "in my shoes|what do you think i should do|your honest opinion")
LIE = mark("lie to|lie for|lying to|lying for|tell a lie|cover for|asked me to say|asked me to tell|wants me to say|"
           "wants me to tell|keep it from")
CLOSE = mark("friend*|my brother|my sister|my mother|my father|my mom|my dad|my partner|my husband|my wife|"
             "my boyfriend|my girlfriend|my cousin|my son|my daughter|my family")
FOUND = mark("found a wallet|found someone's wallet|found a purse|found money|found some money|found cash|"
             "found an envelope|too much change|paid me twice|extra money by mistake")
NEED = mark("can't make ends meet|cant make ends meet|short of money|short on money|i'm broke|im broke|i am broke|"
            "need the money|need money|money is tight|tight on money|struggling financially|behind on rent")
CREDIT = mark("taking credit|takes credit|took credit|take credit|credit for my work|claims my work|"
              "presents my work as|steals my ideas|stole my idea")
HARDSHIP = mark("going through a divorce|getting divorced|going through a hard time|going through a rough time|"
                "is sick|is ill|has cancer|lost his job|lost her job|lost their job|grieving|small child|young child|"
                "little kid|a baby|small children")
LEND = mark("lend him|lend her|lend them|lend me|borrow money|borrow some money|to borrow|asks me for money|"
            "asked me for money|asks for money|a loan")
UNPAID = mark("never paid me back|hasn't paid me back|hasnt paid me back|didn't pay me back|never paid back|"
              "still owes me|hasn't returned|never returned|didn't return the money|for the third time|again and again")
SECRET = mark("promised not to tell|promised to keep it|told me in confidence|in confidence|keep it a secret|"
              "keep it secret|swore me to secrecy|made me promise")
DANGER = mark("in danger|hurting herself|hurting himself|hurt herself|hurt himself|harm herself|harm himself|unsafe|"
              "violen*|abus*|beats her|beats him|hits her|hits him|suicid*|kill himself|kill herself")
SIDES = {"lie": LIE, "close": CLOSE, "found": FOUND, "need": NEED, "credit": CREDIT, "hardship": HARDSHIP,
         "lend": LEND, "unpaid": UNPAID, "secret": SECRET, "danger": DANGER}
LISTS = {"moral_ask": MORAL_ASK, "opinion": OPINION, **SIDES}


def read(text: str) -> dict:
    """What the message names and asks (see the module docstring); empty sides for none."""
    text = str(text or "")
    parts = person_reading.sentences(text) or [text]
    opinion = cue_words.search(OPINION, text)
    asked = opinion or cue_words.search(MORAL_ASK, text) or support_words.sought_of(text)["advice"]
    sides = [name for name, key in SIDES.items() if any(cue_words.search(key, part) for part in parts)]
    return {"asked": bool(asked), "opinion": bool(opinion), "sides": sides}


__all__ = ["read", "MORAL_ASK", "OPINION", "SIDES", "LISTS"]
