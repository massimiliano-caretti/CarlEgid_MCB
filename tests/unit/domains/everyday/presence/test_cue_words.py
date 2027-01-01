"""
The cue lists of the user's words in every language of the interface (engine/domains/everyday/presence/cue_words.py):

  - the phrase syntax (optional word, prefix, apostrophes, Chinese / Japanese substrings, the union of the catalogs);
  - the list pragmatics.py reads is translated in every catalog, and everyday sentences hold none of its phrases.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words
from engine.domains.everyday.presence.pragmatics import IRONY_CUES

EVERYDAY = [
    "The meeting is at noon in the main room.", "I bought bread and milk this morning.",
    "Domani vado al mercato con mia madre.", "Il treno parte alle nove.", "Le marché ouvre à huit heures.",
    "El mercado abre a las ocho.", "Der Markt öffnet um acht Uhr.", "O mercado abre às oito.",
    "Рынок открывается в восемь.", "市场八点开门。", "市場は八時に開きます。",
]


def test_the_phrase_syntax():
    assert cue_words.alternative("i'm (so) sad") and cue_words.pattern("i'm (so) sad|x y").search("I’m  SO sad")
    found = cue_words.pattern("i'm (so) sad")
    assert found.search("i'm sad") and found.search("I'm so sad") and not found.search("i'm also sad")
    assert cue_words.pattern("sogn*").search("ho sognato") and not cue_words.pattern("sogn*").search("bisogno")
    assert cue_words.pattern("game").search("a game!") and not cue_words.pattern("game").search("gamer")
    assert cue_words.pattern("难过").search("我今天很难过啊")                 # no word boundaries in Chinese
    assert cue_words.pattern("(word)").search("(word)") and not cue_words.pattern("(word)").search("word")
    assert not cue_words.pattern("(?!x)x").search("") and cue_words.source("") == "(?:(?!x)x)"
    start = cue_words.pattern("ok|okay", start=True)
    assert start.search("  ok, fine") and not start.search("fine, ok")


def test_the_list_read_has_its_phrases_in_every_catalog():
    found = cue_words.by_language(IRONY_CUES)
    assert set(found) == {"en", *cue_words.codes()}
    for code, phrases in found.items():
        assert phrases and all(cue_words.pattern(IRONY_CUES).search(phrase.replace("*", "")) for phrase in phrases), code


@pytest.mark.parametrize("text", EVERYDAY)
def test_everyday_sentences_hold_no_phrase_of_it(text):
    assert not cue_words.pattern(IRONY_CUES).search(text)
