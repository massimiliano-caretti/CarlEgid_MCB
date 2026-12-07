"""
Follow-ups of the language review of 22 November 2026:

  - the gender review rewrote noun phrases as if they were pronouns: "Ho un caro amico" (someone else) became "Ho un
    cara amica", "Sei un caro amico" to a woman "Sei un cara amica"; now only the one called or the two of them, the
    article and a possessive after the noun agreeing (noun_phrases.py), for a male person too;
  - "voi" is right with more than one listener (speech_slips), the chat gate asks for "tu" in a chat;
  - the date check's notes and the upcoming line follow the turn's language, and the Now line is still read back.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from engine.agents.loop import date_check, grammar_slips
from engine.assistant.style import gender_agreement, speech_slips
from engine.assistant.style.friend_gender import to_friend
from engine.core.awareness import calendar_names
from engine.memory import upcoming


@pytest.mark.parametrize("before, after", [
    ("Sei un caro amico mio.", "Sei una cara amica mia."),
    ("Sei un amico mio.", "Sei un'amica mia."),
    ("Caro amico, come stai?", "Cara amica, come stai?"),
    ("Tu hai vinto questo turno, caro amico!", "Tu hai vinto questo turno, cara amica!"),
    ("Siamo buoni amici, noi due.", "Siamo buone amiche, noi due."),
    ("Parliamo come dei veri amici.", "Parliamo come delle vere amiche."),
    ("Lo abbiamo fatto entrambi.", "Lo abbiamo fatto entrambe."),
])
def test_the_phrases_naming_her_or_both_agree_with_their_article(before, after):
    assert to_friend(before, "feminine", "feminine") == after
    assert gender_agreement.between_women(before) == after


@pytest.mark.parametrize("kept", ["Ho un caro amico a Roma.", "È un amico mio.", "Ho incontrato due amici al bar.",
                                  "Abbiamo letto entrambi i libri.", 'Mi ha scritto "caro amico".'])
def test_the_phrases_naming_someone_else_stay(kept):
    assert to_friend(kept, "feminine", "feminine") == kept


@pytest.mark.parametrize("own", ["feminine", "masculine"])
def test_a_man_spoken_to_gets_his_own_article(own):
    assert to_friend("Sei una cara amica.", own, "masculine") == "Sei un caro amico."
    assert to_friend("Siamo buone amiche.", own, "masculine") == "Siamo buoni amici."
    assert to_friend("Ho una cara amica.", own, "masculine") == "Ho una cara amica."


def test_voi_is_right_with_more_than_one_listener():
    line = "Sì, certo, raccontatelo pure."
    assert speech_slips.found(line) and speech_slips.found(line, one_listener=False) == []


def _chat(participants: list) -> SimpleNamespace:
    conversations = SimpleNamespace(get_conversation=lambda cid: {"id": cid, "participants": participants})
    agent = SimpleNamespace(answer_words_check=True)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent), conversations=conversations),
                           echo_request="", _config=SimpleNamespace(coding=False, stream_to_user=True), tool_log=[],
                           _ctx=SimpleNamespace(plan_mode=False, restricted=False, delegation_depth=0,
                                                conversation_id="c1"))


def test_the_chat_gate_asks_for_tu_in_a_chat():
    answer = ("Grazie a voi per questa bella serata di musica e di parole, è molto gentile da parte vostra: non vedo "
              "l'ora di sapere come è andata, raccontatemelo pure con calma quando potete.")
    assert "\"tu\"" in grammar_slips.note(_chat([]), answer)


def test_the_date_check_notes_follow_the_turn_language():
    friday = datetime(2026, 11, 20, 10, 0)
    calendar_names.dates_in("it")
    try:
        hits = date_check.check("Domani, sabato, ci vediamo. Il 22 novembre è lunedì.", friday)
        facts = " ".join(hit.fact for hit in hits)
        assert "domenica" in facts and "22 novembre 2026" in facts and "Sunday" not in facts
        loop = SimpleNamespace(_turn_note="- Now: venerdì 20 novembre 2026, 10:00 (morning)")
        assert date_check.turn_moment(loop).strftime("%d %m %Y %H:%M") == "20 11 2026 10:00"
        assert upcoming._day(date(2026, 11, 23), date(2026, 11, 22)) == "lun 23 nov (tomorrow)"
    finally:
        calendar_names.dates_in(None)
    hits = date_check.check("Il 22 novembre è lunedì.", friday)
    assert "Sunday" in " ".join(hit.fact for hit in hits)                  # no turn language: English, as before


def test_the_pronoun_of_a_named_person_follows_the_names_given_and_no_persons_are_looked_up():
    from engine.assistant.style import named_pronoun

    said = "Passerò io il messaggio a Nonna e gli dirò che arrivi domani."
    assert named_pronoun.fix(said, {"nonna": "feminine"}) == "Passerò io il messaggio a Nonna e le dirò che arrivi domani."
    assert named_pronoun.fix(said) == said                     # no names: CarlEgid has no persons to look up
    assert not hasattr(named_pronoun, "genders")
