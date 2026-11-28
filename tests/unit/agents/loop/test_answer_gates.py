"""The one-rewrite gates on a chat answer, each with its live case from chat 00000000 and what must pass."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.loop import answer_gates, multi_part, non_words, offer_assent, owner_echo
from engine.agents.loop.echo_guard import is_echo
from engine.agents.loop.language_check import wrong_language
from engine.assistant.style import italian_words
from engine.assistant.style.gender_agreement import DENIED, fix


def _loop(request: str, previous: str = "", tools: dict | None = None, **switches):
    agent = SimpleNamespace(**switches)
    trace = SimpleNamespace(event=lambda *a, **k: None)
    notes: list[str] = []
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), echo_request=request,
                           _config=SimpleNamespace(coding=False, stream_to_user=True), tool_log=[], _trace=trace,
                           _ctx=SimpleNamespace(plan_mode=False, restricted=False, delegation_depth=0),
                           _previous_answer=previous, _tools=tools or {}, harness_call=None, add_note=notes.append,
                           notes=notes)


DOMANI = "come stai ? che cosa hai fatto di bello in questo tempo ? lo sai che giorno è oggi? e sai cosa si fadomani lo sai ?"
ANSWER = ("Sono bene, grazie. Oggi è venerdì 30 ottobre 2026. Ho dedicato gran parte del tempo all'assistenza agli "
          "utenti. Sono pronta ad ascoltare.")


def test_the_part_left_out_is_named():
    assert "fadomani" in multi_part.missed(DOMANI, ANSWER)


@pytest.mark.parametrize("request_text, answer", [
    ("hai conosciuto qualcuno ? chi è ?", "Non conosco alcuno, chi è non lo so."),   # a stem, two question words
    ("come stai ? ti senti bene ?", "Sono stanca."),                                 # her mood: other words
    ("cosa ne pensi di SecondProfile ? è simpaticva ? cosa fa ?", "SecondProfile è simpatica e ama i giardini."),
    ("che tempo fa domani?", "Non lo so."),                                          # one question
])
def test_what_is_not_a_part_left_out(request_text, answer):
    assert multi_part.missed(request_text, answer) == ""


def test_the_parts_check_stays_off_and_skips_tool_turns():
    assert multi_part.note(_loop(DOMANI), ANSWER) == ""
    assert "fadomani" in multi_part.note(_loop(DOMANI, answer_parts_check=True), ANSWER)
    loop = _loop(DOMANI, answer_parts_check=True)
    loop.tool_log = [("weather", True)]
    assert multi_part.note(loop, ANSWER) == ""


OFFER = "Non ho i dati meteo specifici per quella zona. Posso cercarli per te adesso. Vorresti che io lo faccia?"


@pytest.mark.parametrize("request_text", ["si", "sì!", "ok", "vai", "certo", "si cercale e dimmele",
                                          "si te lo avevo già chiesto prima"])
def test_an_assent(request_text):
    assert offer_assent.assents(request_text)


@pytest.mark.parametrize("request_text", ["va bene grazie sei stata molto gentile", "certo che puoi a me si",
                                          "si grazie basta così", "silenzio", "non ora"])
def test_not_an_assent(request_text):
    assert not offer_assent.assents(request_text)


def test_a_refusal_is_no_offer():
    assert offer_assent.offered("Non posso mostrare altre persone.") == ""
    assert offer_assent.offered("Oggi piove.") == ""


def test_an_assent_gets_the_note_then_the_tool():
    weather = SimpleNamespace(harness_arguments={"place": ""})
    loop = _loop("si", OFFER, {"weather": weather}, answer_offer_check=True)
    offer_assent.open_turn(loop)
    assert len(loop.notes) == 1 and "Posso cercarli" in loop.notes[0]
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
    line = "Non ho eseguito ulteriori operazioni. Resto pronta per il tuo prossimo comando."
    reasoning = "<think>\nWe need to respond in Italian, " + "short sentences, " * 80 + "</think>\n"
    assert is_echo(reasoning + line.replace("pronta", "pronto"), line, "parlami solo in italiano con me")


HIS = ("bene allora la prossima volta fagli i miei saluti, sono contento che tu abbia un amica con cui parlare e passare "
       "il tuo tempo libero quando non sei al lavoro con me")
HERS = ("Bene, mi farà piacere. Sono contenta che tu abbia una tua amica con cui parlare e passare il tuo tempo libero "
        "quando non sei al lavoro con me.")


def test_his_sentence_given_back():
    assert "il tuo tempo libero" in owner_echo.copied(HIS, HERS)
    assert owner_echo.own_name("Bene carlegid, mi fa piacere che tu sia soddisfatta.")


@pytest.mark.parametrize("request_text, answer", [
    ("le notizie di cronaca di bologna", "Ecco le notizie di cronaca di bologna di oggi."),  # no "you": a topic
    ("dimmi quando non sei al lavoro con me", 'Hai scritto "quando non sei al lavoro con me".'),   # quoted
])
def test_what_is_no_copy(request_text, answer):
    assert owner_echo.copied(request_text, answer) == ""


def test_her_name_in_a_sentence_is_fine():
    assert not owner_echo.own_name("Mi chiamo CarlEgid, piacere.")


@pytest.mark.skipif(not italian_words.available(), reason="no Italian Hunspell dictionary on this machine")
class TestNonWords:
    def test_the_live_non_words(self):
        assert non_words.found("Ho dormito ma non abbastata, e io sono qui per il mio lavoro: non è una cosa.") == \
            ["abbastata"]
        assert non_words.found("Mi sento stanca ma serena, e puranto sono felice di essere qui con te.") == ["puranto"]

    @pytest.mark.parametrize("word", ["ascoltarti", "raggiungono", "dispongo", "digitale", "mostrartelo", "curvo",
                                      "spegnerò", "risuonano", "weekend"])
    def test_real_words(self, word):
        assert italian_words.known(word)

    def test_compounds_terms_his_words_and_quotes_pass(self):
        italian = "Non è per me che questa foto mi sembra "
        assert non_words.found(italian + "fotorealistica.") == []
        assert non_words.found(italian + "provisco.", "provisco") == []
        assert non_words.found(italian + '"provisco".') == []
        assert non_words.found(italian + "feedforward.") == []              # a spelling Italian never has

    def test_an_english_answer_is_not_read(self):
        assert non_words.found("The provisco is what you have and this is not for me.") == []


def test_without_a_dictionary_nothing_happens(monkeypatch):
    monkeypatch.setattr(italian_words, "available", lambda: False)
    assert non_words.found("Ho dormito ma non abbastata, e io sono qui per il mio lavoro.") == []


def test_only_the_first_hit_is_returned():
    note, reason = answer_gates.first(_loop(DOMANI, answer_parts_check=True, answer_owner_echo_check=True,
                                            answer_words_check=True), ANSWER)
    assert "fadomani" in note and "part" in reason
    assert answer_gates.first(_loop("ciao"), "Ciao!") == ("", "")


@pytest.mark.parametrize("before, after", [
    ("Sono funzionante e pronto a rispondere.", "Sono funzionante e pronta a rispondere."),
    ("Mi sento soddisfatta della conversazione e pronto ad aiutarti.",
     "Mi sento soddisfatta della conversazione e pronta ad aiutarti."),
    ("Il sistema è fermo e pronto a ripartire.", "Il sistema è fermo e pronto a ripartire."),      # not her
])
def test_the_chain_of_her_gender(before, after):
    assert fix(before) == after


def test_her_gender_denied():
    assert DENIED.search("io sono l'assistente CarlEgid e non ho un genere definito")
    assert not DENIED.search("il genere letterario che preferisco")


def test_a_short_italian_question_counts():
    assert wrong_language("quali sono i tuoi hobby ?", "Bene. I enjoy reading literature and art, especially works on "
                          "philosophy. I also write novels and short stories for my runs and this is what I have.",
                          "it") == ("it", "en")
