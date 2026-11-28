"""
Whole sentences and whole thoughts after a cut (engine/assistant/style/sentence_cut.py leaning / mended, used by the
plain-talk trim): the owner's chat of 24 November 2026 -- a reply cut began with an emoji alone, or ended on a
sentence that pointed back to the cut one. Quotes rewritten neutral.
"""

from __future__ import annotations

from engine.assistant.language import self_claim_words as words
from engine.assistant.style.sentence_cut import leaning, mended


def test_leaning_needs_a_cut_right_before():
    text = "Ho letto. Poi ho dormito."
    spans = words.sentences(text)
    assert leaning(text, [], spans) == []
    assert leaning(text, [spans[0]], spans) == spans


def test_the_final_pass_drops_an_open_end_and_a_wordless_opening():
    assert mended("Ecco cosa penso.\n\n**Le mie paure:**") == "Ecco cosa penso."
    assert mended("Ecco cosa penso. E poi,") == "Ecco cosa penso."
    assert mended("💙\n\nEra una bella giornata.") == "Era una bella giornata."
    assert mended("Va bene 😊") == "Va bene 😊"
    assert mended("Ecco:") == "Ecco:"                                   # nothing whole would be left: as it was
    assert mended("Ti mando il codice: `x = 1`") == "Ti mando il codice: `x = 1`"
