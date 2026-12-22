"""
DESK-10's local reading of an utterance (engine/tools/desktop/voice_words.py, pure): the control words only as the
whole utterance, the recogniser's inventions on silence, CarlEgid's own echo, the corrections, a dictation never
split, what a partial may say.
"""

from __future__ import annotations

import pytest

from engine.tools.desktop import instant_grammar
from engine.tools.desktop import voice_words as words

CONTROL = [
    ("Fermati!", words.STOP), ("stop", words.STOP), ("Stop.", words.STOP), ("ok fermati subito", words.STOP),
    ("no, fermati", words.STOP), ("basta così", words.STOP), ("ferma tutto", words.STOP), ("stop stop", words.STOP),
    ("Basta!", words.STOP), ("stop everything", words.STOP), ("CarlEgid, fermati", words.STOP),
    ("Continua.", words.RESUME), ("vai avanti", words.RESUME), ("riprendi", words.RESUME), ("go on", words.RESUME),
    ("aspetta", words.HOLD), ("un attimo", words.HOLD), ("no", words.HOLD), ("No no.", words.HOLD),
    ("wait", words.HOLD),
    # never a control word inside a longer request
    ("premi alt f4", ""), ("ferma la musica", ""), ("stoppa il video su youtube", ""), ("continua a scrivere", ""),
    ("basta con le notifiche, chiudile", ""), ("aspetta che finisca e poi salva", ""), ("", ""),
]


@pytest.mark.parametrize("text,expected", CONTROL)
def test_control_words_only_as_the_whole_utterance(text, expected):
    assert words.control(text) == expected


@pytest.mark.parametrize("text", ["", "  ", "Grazie.", "grazie per la visione!", "Sottotitoli a cura di QTSS",
                                  "Thanks for watching!", "...", "you"])
def test_the_recognisers_inventions_on_silence_are_noise(text):
    assert words.is_noise(text)


@pytest.mark.parametrize("text", ["scorri in basso", "grazie, ora chiudi la finestra", "ok"])
def test_real_requests_are_not_noise(text):
    assert not words.is_noise(text)


def test_carlegids_echo_is_recognised_and_the_owner_is_not():
    spoken = ["Scorro in basso di 5 scatti.", "Ho aperto la calcolatrice."]
    assert words.is_echo("scorro in basso di cinque scatti", spoken)
    assert words.is_echo("ho aperto la calcolatrice", spoken)
    assert not words.is_echo("scorri in basso", spoken)                   # the owner's own (different) words
    assert not words.is_echo("apri la calcolatrice", spoken)
    assert not words.is_echo("scorro", spoken)                            # one word is never enough
    assert not words.is_echo("ho aperto la calcolatrice", [])


GOALS = [
    # (utterance, goal text, instant, corrected)
    ("Scorri in basso.", "Scorri in basso.", True, False),
    ("scorri in basso, anzi in alto", "scorri in alto", True, True),
    ("premi invio, no anzi premi esc", "premi esc", True, True),
    ("apri la calcolatrice anzi il terminale", "apri il terminale", True, True),
    ("Scusa, scorri in basso", "scorri in basso", True, False),
    ("nuova scheda, cioè no, chiudi la scheda", "chiudi la scheda", True, True),
    ("scroll down, I mean up", "scroll up", True, True),
    # the model reads the correction whole: it needs the old words
    ("apri il documento, anzi quello di ieri", "apri quello di ieri", True, True),   # instant only if it exists
    ("invia la fattura, anzi cerca bolletta", "invia la fattura, anzi cerca bolletta", False, True),
    ("apri il documento, anzi...", "apri il documento, anzi...", False, True),
    ("apri il file invece di chiuderlo", "apri il file invece di chiuderlo", False, False),
    # a dictation types its words as said, "anzi" included
    ("scrivi la frase apri anzi chiudi", "scrivi la frase apri anzi chiudi", True, False),
    ("riassumi questa pagina", "riassumi questa pagina", False, False),
]


@pytest.mark.parametrize("text,goal,instant,corrected", GOALS)
def test_the_goal_of_an_utterance(text, goal, instant, corrected):
    found = words.goal(text, instant_grammar.parse)
    assert (found.text, found.instant, found.corrected) == (goal, instant, corrected)


def test_the_corrected_words_are_kept_as_dropped():
    assert words.goal("scorri in basso, anzi in alto", instant_grammar.parse).dropped == "scorri in basso"
    assert words.split_correction("apri il documento... anzi quello di ieri") == ("apri il documento",
                                                                                "quello di ieri")
    assert words.split_correction("scorri in basso") == ("", "scorri in basso")


def test_a_partial_names_its_command_and_its_correction_but_decides_nothing():
    view = words.partial_view("premi invio", instant_grammar.parse)
    assert (view.command, view.control, view.correction) == ("key", "", False)
    view = words.partial_view("premi invio, no anzi", instant_grammar.parse)
    assert view.correction is True
    assert words.partial_view("ferm", instant_grammar.parse).control == ""
    assert words.partial_view("fermati", instant_grammar.parse).control == words.STOP


@pytest.mark.parametrize("text,goal,instant", [
    ("Scorrì in basso.", "scorri in basso.", True),           # how faster-whisper small heard Piper's "scorri" (bench)
    ("Scorre in basso.", "scorri in basso.", True),
    ("Scori in basso, anzi in alto.", "scorri in alto", True),
    ("Scuori in basso anzi in alto.", "scorri in alto", True),
    ("Scorre il fiume", "Scorre il fiume", False),            # not a command once respelled: the words as heard
    ("scorri in basso", "scorri in basso", True),
])
def test_the_local_stts_measured_mishearings_of_a_command_verb(text, goal, instant):
    found = words.goal(text, instant_grammar.parse)
    assert (found.text, found.instant) == (goal, instant)
    assert words.goal("Scorrì in basso.").text == "Scorrì in basso."      # no grammar: never respelled


def test_a_misheard_stop_word_still_stops():
    assert words.control("Sermati") == words.STOP                         # a false stop is the safe side


@pytest.mark.parametrize("heard", ["scorrì in basso", "scori in basso", "scuori in basso", "scuole in basso",
                                   "squari in basso", "scuari in basso"])
def test_a_measured_mishearing_of_scorri_becomes_the_instant_command(heard):
    found = words.goal(heard, instant_grammar.parse)
    assert found.instant and found.text == "scorri in basso"


def test_a_mishearing_is_respelled_only_when_the_result_is_an_instant_command():
    found = words.goal("scuole elementari di roma", instant_grammar.parse)
    assert not found.instant and found.text == "scuole elementari di roma"


@pytest.mark.parametrize("heard", ["scuole elementari", "scuola in basso a destra del foglio", "scrivi in basso",
                                   "apri in basso", "premi in basso", "sposta in basso", "scuole"])
def test_a_scroll_shaped_word_is_respelled_only_before_a_scroll_direction_alone(heard):
    found = words.goal(heard, instant_grammar.parse)
    assert found.text != "scorri in basso" or heard.startswith("scrivi")


def test_a_scroll_shaped_word_keeps_the_direction():
    assert words.goal("squari in alto", instant_grammar.parse).text == "scorri in alto"
    assert words.goal("scuole giù", instant_grammar.parse).text == "scorri giù"
