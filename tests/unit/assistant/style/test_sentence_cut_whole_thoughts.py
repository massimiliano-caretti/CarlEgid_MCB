"""
Whole sentences after a cut (engine/assistant/style/sentence_cut.py mended, used by the plain-talk trim): a cut reply
never begins with an emoji alone nor ends on an open sentence.
"""

from __future__ import annotations

from engine.assistant.style.sentence_cut import mended


def test_the_final_pass_drops_an_open_end_and_a_wordless_opening():
    assert mended("Ecco cosa penso.\n\n**Le mie paure:**") == "Ecco cosa penso."
    assert mended("Ecco cosa penso. E poi,") == "Ecco cosa penso."
    assert mended("💙\n\nEra una bella giornata.") == "Era una bella giornata."
    assert mended("Va bene 😊") == "Va bene 😊"
    assert mended("Ecco:") == "Ecco:"                                   # nothing whole would be left: as it was
    assert mended("Ti mando il codice: `x = 1`") == "Ti mando il codice: `x = 1`"
