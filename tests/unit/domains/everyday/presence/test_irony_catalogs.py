"""
R15.10: a likely irony read in every interface language (pragmatics.IRONY_CUES through the catalogs), besides the
Italian / English pattern; everyday sentences of the same languages are not one. A lower bound with low confidence:
the cue only makes her ask lightly.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words, pragmatics


@pytest.mark.parametrize("text", [
    "Na toll, schon wieder kaputt", "Только этого не хватало", "这下可好了，又坏了", "はいはい、わかりました",
    "Era só o que me faltava", "Il ne manquait plus que ça", "Lo que me faltaba, otra vez", "ci mancava solo questa",
    "sì, come no", "oh great, it broke again",
])
def test_a_likely_irony_in_each_language(text):
    assert pragmatics.IRONY in pragmatics.analyse(text).kinds()


@pytest.mark.parametrize("text", [
    "Das ist toll, danke", "Спасибо, всё работает", "好的，谢谢", "ありがとうございます", "Obrigado, funcionou",
    "Merci, ça marche", "Gracias, funciona", "Grazie, funziona", "That works, thanks",
])
def test_an_everyday_sentence_is_no_irony(text):
    assert pragmatics.IRONY not in pragmatics.analyse(text).kinds()


def test_the_list_is_translated_in_every_catalog():
    assert set(cue_words.by_language(pragmatics.IRONY_CUES)) >= set(cue_words.codes())
