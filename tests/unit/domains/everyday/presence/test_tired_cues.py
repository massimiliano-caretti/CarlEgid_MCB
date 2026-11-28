"""
A short or bad night and sleepiness with words between are tiredness (live 2026-10-27, 04:08: "sono le 4 di notte?
ho dormito poco perchè devo lavorare ed ho ancora un po sonno" had no cue). In every language of the catalogs; a good
night or a plan to sleep is no cue.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words, tone

@pytest.mark.parametrize("text", [
    "ho ancora un po' di sonno", "ho ancora sonno", "ho tanto sonno", "stanotte non ho dormito", "ho dormito male",
    "I barely slept", "I didn't sleep much", "what a short night", "j'ai mal dormi", "j'ai encore un peu sommeil",
    "Ich habe schlecht geschlafen", "dormí poco anoche", "tengo mucho sueño", "dormi mal esta noite",
    "я не выспалась", "昨晚没睡好", "寝不足です",
])
def test_a_short_night_or_sleepiness_is_tiredness(text):
    assert cue_words.found(tone.TIRED, text), text


@pytest.mark.parametrize("text", [
    "Ho dormito benissimo, grazie!", "domani vado a dormire presto", "Il treno parte alle nove.", "I slept well",
    "I'll sleep early tonight", "J'ai bien dormi", "Ich habe gut geschlafen", "Dormí muy bien",
])
def test_a_good_night_or_a_plan_to_sleep_is_not(text):
    assert not cue_words.found(tone.TIRED, text), text
