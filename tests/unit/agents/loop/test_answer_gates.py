"""The one-rewrite gates on a chat answer, each with a case it must catch and what must pass."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.loop import answer_gates, multi_part, non_words, offer_assent
from engine.agents.loop.echo_guard import is_echo
from engine.agents.loop.language_check import wrong_language
from engine.assistant.style import italian_words


def _loop(request: str, previous: str = "", tools: dict | None = None, **switches):
    agent = SimpleNamespace(**switches)
    trace = SimpleNamespace(event=lambda *a, **k: None)
    notes: list[str] = []
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), echo_request=request,
                           _config=SimpleNamespace(coding=False, stream_to_user=True), tool_log=[], _trace=trace,
                           _ctx=SimpleNamespace(plan_mode=False, restricted=False, delegation_depth=0),
                           _previous_answer=previous, _tools=tools or {}, harness_call=None, add_note=notes.append,
                           notes=notes)


PARTS = ("come va il lavoro ? quali libri hai rimesso a posto sullo scaffale ? mi dici a che piano siamo? e poi quando "
         "chiudelasala di lettura ?")
ANSWER = ("Procede bene, grazie. Siamo al secondo piano, tra le mappe. Ho rimesso a posto pochi libri, gli altri sono "
          "ancora in prestito. Dimmi pure se serve altro.")


def test_the_part_left_out_is_named():
    assert "chiudelasala" in multi_part.missed(PARTS, ANSWER)


@pytest.mark.parametrize("request_text, answer", [
    ("hai trovato qualcosa ? dov'era ?", "Non trovo niente, dov'era non lo so."),          # a stem, two question words
    ("come ti senti ? ti piace il posto ?", "Con tanta fame."),                       # its mood: other words
    ("com'è la ciclabile ? è scorrevvole ? cosa c'è ?", "La ciclabile è scorrevole e c'è una fontana."),
    ("a che ora apre il mercato?", "Non lo so."),                                    # one question
])
def test_what_is_not_a_part_left_out(request_text, answer):
    assert multi_part.missed(request_text, answer) == ""


def test_the_parts_check_stays_off_and_skips_tool_turns():
    assert multi_part.note(_loop(PARTS), ANSWER) == ""
    assert "chiudelasala" in multi_part.note(_loop(PARTS, answer_parts_check=True), ANSWER)
    loop = _loop(PARTS, answer_parts_check=True)
    loop.tool_log = [("weather", True)]
    assert multi_part.note(loop, ANSWER) == ""


OFFER = "Il bollettino della pioggia qui non c'è. Posso guardare il meteo con lo strumento. Vuoi che lo apra?"


@pytest.mark.parametrize("request_text", ["si", "sì!", "ok", "vai", "certo", "si cercalo e stampalo",
                                          "si è lo stesso modulo dell'altra volta"])
def test_an_assent(request_text):
    assert offer_assent.assents(request_text)


@pytest.mark.parametrize("request_text", ["va bene grazie ora è tutto chiaro", "certo che la porta si apre",
                                          "si grazie non serve altro", "aspetta", "più tardi"])
def test_not_an_assent(request_text):
    assert not offer_assent.assents(request_text)


def test_a_refusal_is_no_offer():
    assert offer_assent.offered("Non posso aprire altre pagine.") == ""
    assert offer_assent.offered("Oggi piove.") == ""


def test_an_assent_gets_the_note_then_the_tool():
    weather = SimpleNamespace(harness_arguments={"place": ""})
    loop = _loop("si", OFFER, {"weather": weather}, answer_offer_check=True)
    offer_assent.open_turn(loop)
    assert len(loop.notes) == 1 and "Posso guardare il meteo" in loop.notes[0]
    offer_assent.open_turn(loop)
    assert len(loop.notes) == 1                                  # once
    assert offer_assent.schedule(loop) == "weather"
    assert loop.harness_call["name"] == "weather" and "weather" in loop.harness_note
    loop.harness_call = None
    assert offer_assent.schedule(loop) == ""                     # once


def test_an_offer_with_no_tool_of_the_turn_stays_a_note_and_off_is_off():
    loop = _loop("si", OFFER, answer_offer_check=True)
    offer_assent.open_turn(loop)
    assert loop.notes and offer_assent.schedule(loop) == ""
    loop = _loop("si", OFFER)
    offer_assent.open_turn(loop)
    assert not loop.notes


def test_the_same_line_three_times_is_an_echo_even_with_its_reasoning():
    line = "Nessun altro lavoro in corso. Sono pronta quando vuoi aprire una nuova scheda."
    reasoning = "<think>\nWe need to respond in Italian, " + "short sentences, " * 80 + "</think>\n"
    assert is_echo(reasoning + line.replace("pronta", "pronto"), line, "usa sempre l'italiano per favore")


@pytest.mark.skipif(not italian_words.available(), reason="no Italian Hunspell dictionary on this machine")
class TestNonWords:
    def test_non_words(self):
        assert non_words.found("Ho spostato i libri ma non sufficentata, e sono qui per il banco: non è tardi.") == \
            ["sufficentata"]
        assert non_words.found("La sala è piccola, e tuttavolo sono contenta di tenerla in ordine.") == \
            ["tuttavolo"]

    @pytest.mark.parametrize("word", ["ascoltarti", "raccolgono", "dispongo", "digitale", "spiegartelo", "curvo",
                                      "spegnerò", "rimbalzano", "weekend"])
    def test_real_words(self, word):
        assert italian_words.known(word)

    def test_compounds_terms_the_persons_words_and_quotes_pass(self):
        italian = "Non è per il prezzo che la stampa mi sembra "
        assert non_words.found(italian + "fotorealistica.") == []
        assert non_words.found(italian + "sgranisco.", "sgranisco") == []
        assert non_words.found(italian + '"sgranisco".') == []
        assert non_words.found(italian + "feedforward.") == []              # a spelling Italian never has

    def test_an_english_answer_is_not_read(self):
        assert non_words.found("The sgranisco is what you have and this is not for me.") == []


def test_without_a_dictionary_nothing_happens(monkeypatch):
    monkeypatch.setattr(italian_words, "available", lambda: False)
    assert non_words.found("Ho spostato i libri ma non sufficentata, e io sono qui per il banco.") == []


def test_only_the_first_hit_is_returned():
    note, reason = answer_gates.first(_loop(PARTS, answer_parts_check=True, answer_words_check=True), ANSWER)
    assert "chiudelasala" in note and "part" in reason
    assert answer_gates.first(_loop("ciao"), "Ciao!") == ("", "")


def test_a_short_italian_question_counts():
    assert wrong_language("quali sono le tue mappe ?", "Bene. I keep the maps of the city and of the river, especially "
                          "the ones with the old bridges. I also have a plan of the station, and this is what you can "
                          "read.",
                          "it") == ("it", "en")
