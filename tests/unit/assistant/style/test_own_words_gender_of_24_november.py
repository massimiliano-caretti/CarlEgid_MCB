"""The speaker's own words in the speaker's gender in an owner chat (style/self_gender.py; 24 November 2026: a male
person's answers said of himself what a woman says): the dictionary's rule, its always-on repair of a personal
answer, and the correction notes' examples said in his or her gender."""

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.style import gender_agreement, own_gender, self_gender
from engine.assistant.style.italian_words import available

pytestmark = pytest.mark.skipif(not available(), reason="no Italian dictionary on this machine")


def test_a_mans_feminine_words_of_himself_are_made_masculine():
    text = "Io mi sento bene, anzi: sono soddisfatta del progetto. Oggi sono un po' agitata."
    assert self_gender.agreed(text, "masculine") == \
        "Io mi sento bene, anzi: sono soddisfatto del progetto. Oggi sono un po' agitato."


def test_a_womans_masculine_words_of_herself_are_made_feminine():
    assert self_gender.agreed("Stasera mi sento molto stanco e sarò più quieto.", "feminine") == \
        "Stasera mi sento molto stanca e sarò più quieta."


def test_each_speakers_right_words_stay():
    assert self_gender.mismatches("Sono soddisfatto e mi sento tranquillo.", "masculine") == []
    assert self_gender.mismatches("Sono soddisfatta e mi sento tranquilla.", "feminine") == []


def test_adverbs_the_persons_words_quotes_and_no_gender_pass():
    for text in ("Sono molto contento.", "Sono solo curioso di saperlo.", "Ero anche molto attento.",
                 "Tu sei stanca? Lei è contenta.", "Mi ha scritto: \"sono stanca\".", "Ci sono tutto il giorno."):
        assert self_gender.mismatches(text, "masculine") == [], text
    assert self_gender.mismatches("Sono soddisfatta.", "") == []


def test_a_notes_examples_in_the_speakers_gender_and_a_wrong_form_shown_as_wrong_stays():
    note = 'After "sono" say how you are ("sono riposata", never "sono riposa"); to the person: "non sei sola".'
    assert self_gender.examples(note, "masculine") == \
        'After "sono" say how you are ("sono riposato", never "sono riposa"); to the person: "non sei sola".'
    assert self_gender.examples(note, "feminine") == note
    assert self_gender.examples('say "mi sento sereno"', "feminine") == 'say "mi sento serena"'


def _loop(answer):
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        gender_agreement_fix=False))), _ctx=SimpleNamespace(), turn=SimpleNamespace(content=answer))


@pytest.mark.parametrize("gender, answer, expected", [
    ("masculine", "Oggi sono soddisfatta del lavoro.", "Oggi sono soddisfatto del lavoro."),
    ("feminine", "Oggi sono soddisfatto del lavoro.", "Oggi sono soddisfatta del lavoro."),
])
def test_a_personal_answer_is_repaired_with_the_switch_off(monkeypatch, gender, answer, expected):
    from engine.agents.loop import answer_rewrite
    from engine.assistant.style import assistant_identity

    saved = {}

    async def replace(loop, turn, message_id, text):
        saved["text"] = text
        return "new"
    monkeypatch.setattr(assistant_identity, "speaker_gender", lambda services: gender)
    monkeypatch.setattr(gender_agreement, "applies", lambda loop: True)
    monkeypatch.setattr(answer_rewrite, "replace_streamed", replace)
    loop = _loop(answer)
    assert asyncio.run(gender_agreement.review(loop, loop.turn, "old")) == "new"
    assert saved["text"] == expected


def test_a_right_answer_or_a_turn_that_is_not_personal_is_left(monkeypatch):
    from engine.assistant.style import assistant_identity

    monkeypatch.setattr(assistant_identity, "speaker_gender", lambda services: "masculine")
    monkeypatch.setattr(gender_agreement, "applies", lambda loop: True)
    loop = _loop("Oggi sono soddisfatto.")
    assert asyncio.run(gender_agreement.review(loop, loop.turn, "old")) == "old"
    monkeypatch.setattr(gender_agreement, "applies", lambda loop: False)
    loop = _loop("Oggi sono soddisfatta.")
    assert asyncio.run(gender_agreement.review(loop, loop.turn, "old")) == "old"
