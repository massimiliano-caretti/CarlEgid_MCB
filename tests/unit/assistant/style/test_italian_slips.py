"""
Italian slips of a small model, each with the sentences that must stay as they are:

  - the date of a prompt in the turn's language (calendar_names.dates_in / spoken_date), and the net for an English
    weekday or month left in an Italian sentence (calendar_words);
  - "Addio" as an everyday goodbye, "qual'è", "è meglio che mi riposa" (misforms);
  - non-words the dictionary let through: one opening a sentence, the regular passato
    remoto of a strong verb (italian_words: "prendette");
  - slips of real words (speech_slips): an infinitive before its auxiliary, "stessi" before a subjunctive, a plural
    imperative to one listener, a wrong preposition, a broken idiom, a bare participle, "sta" with a state; the same
    entry point on a chat answer (grammar_slips);
  - "Immagino facilmente che debba cucinare": the formal Lei with an adverb before "che".
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from engine.agents.loop import formal_you, grammar_slips, non_words
from engine.assistant.style import calendar_words, italian_words, misforms, speech_slips
from engine.core.awareness import calendar_names, time_awareness

SUNDAY = datetime(2026, 11, 22, 18, 47)
needs_dictionary = pytest.mark.skipif(not italian_words.available(), reason="no Italian dictionary on this machine")


# -- the date in the turn's language ------------------------------------------------------------------------------------
def test_dates_follow_the_turn_language_when_none_is_given():
    calendar_names.dates_in("it")
    try:
        assert time_awareness.describe_datetime(SUNDAY).startswith("domenica 22 novembre 2026, 18:47")
        assert time_awareness.compact_timestamp(SUNDAY).startswith("Sun 22/11/2026")    # the history's stable stamp
        assert calendar_names.spoken_date(SUNDAY, weekday=False) == "22 novembre"
    finally:
        calendar_names.dates_in(None)
    assert time_awareness.describe_datetime(SUNDAY).startswith("Sunday 22 November 2026")
    assert calendar_names.date_language("Italian") == "it" and calendar_names.date_language("xx") == "en"


@pytest.mark.parametrize("before, after", [
    ("visto che stiamo facendo una bella passeggiata su Sunday, ti va un gelato?",
     "visto che stiamo facendo una bella passeggiata di domenica, ti va un gelato?"),
    ("Il museo resta aperto: visitiamo insieme questo Sunday 22 novembre la nuova mostra, con calma.",
     "Il museo resta aperto: visitiamo insieme questa domenica 22 novembre la nuova mostra, con calma."),
    ("Ci vediamo il 22 November, che ne dici?", "Ci vediamo il 22 novembre, che ne dici?"),
    ("Sunday è il mio giorno preferito, e il Monday non mi piace.",
     "Domenica è il mio giorno preferito, e il lunedì non mi piace."),
])
def test_an_english_day_in_an_italian_sentence_is_made_italian(before, after):
    assert calendar_words.italian(before) == after


@pytest.mark.parametrize("kept", ["Il Black Friday è una follia per me.", "Ho letto il Sunday Times di ieri.",
                                  "I went there on Sunday and it was nice.", 'Il film "Sunday" è bello per me.'])
def test_titles_quotes_and_english_sentences_keep_their_days(kept):
    assert calendar_words.italian(kept) == kept


# -- misforms -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("before, after", [
    ("Non ricordo qual'è la chiave del garage.", "Non ricordo qual è la chiave del garage."),
    ("Addio Giulia, buona domenica.", "Ciao Giulia, buona domenica."),
    ("Addio per oggi, colleghi.", "A presto, colleghi."),
    ("forse è meglio che mi riposa un po'.", "forse è meglio che mi riposi un po'."),
    ("spero che ti manca poco", "spero che ti manchi poco"),
])
@needs_dictionary
def test_everyday_misforms(before, after):
    assert misforms.fix(before) == after


@pytest.mark.parametrize("kept", ["Hai ragione: non è un addio, ma un respiro.", "Ho detto addio a tutto.",
                                  "Addio alle vacanze, purtroppo.", "credo che si tratta di altro"])
def test_the_noun_addio_and_the_free_indicative_stay(kept):
    assert misforms.fix(kept) == kept


# -- non-words ------------------------------------------------------------------------------------------------------------
@needs_dictionary
def test_the_strong_verbs_regular_remote_forms_are_no_words():
    assert not any(italian_words.known(word) for word in ("tenei", "sapé", "prendette", "scrivettero", "avei"))
    assert all(italian_words.known(word) for word in ("volli", "presi", "credei", "temette", "bei", "corretti",
                                                      "vedette", "potei", "dovette"))


@needs_dictionary
def test_a_non_word_opening_a_sentence_is_found_and_a_quoted_one_is_left():
    talk = ("La regola del torneo dice che ogni giocatore \"allenuto\" da un mese può entrare in campo "
            "nel secondo tempo.")
    assert non_words.found(talk) == []                                # a quote: a word may be spoken of
    chat = ("Marco, che bella proposta! Scrivei gli inviti per la festa della scuola. Oggi la stampante "
            "è occupata, quindi li stampo domani mattina.")
    assert non_words.found(chat) == ["scrivei"]                        # the vocative "Marco," is no non-word


# -- slips of real words ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind, text", [
    ("verb_order", "Il pacco è pronto, ma non spedire abbiamo oggi: la posta è chiusa."),
    ("stare_finite", "Chissà come sarebbe se stessi dicessi «Buongiorno» a un treno in partenza?"),
    ("plural_you", "Sì, certo, raccontatelo pure."),
    ("plural_you", "Non preoccuparti del conto, invece ditemi di quel nuovo ristorante."),
    ("wrong_preposition", "Potresti essere intenzionata sul corso di ceramica?"),
    ("broken_idiom", "La partita persa ieri lo ha lasciato amaro in bocca."),
    ("bare_participle", "Domani ho l'esame di guida: sono agita."),
    ("stare_state", "Il cavallo sta davvero stanchissimo oggi."),
])
@needs_dictionary
def test_each_slip_is_found(kind, text):
    assert kind in [found for found, _, _ in speech_slips.found(text)]


@pytest.mark.parametrize("text", [
    "Non sapere è peggio, e per non sbagliare ho chiesto.", "Abbiamo gli stessi interessi e le stesse promesse.",
    "Stavo leggendo un libro.", "Scordatelo, goditelo e raccontamelo dopo.", "Ci sono tante ragnatele.",
    "Sono intenzionata a farlo, capace di tutto.", "Quel finale mi ha lasciato l'amaro in bocca.",
    "Sono qui, ascolta.", "Sono libera oggi e sono calma.", "Stai tranquillo, sto bene.", "Sono state felici.",
    "Legavo le corde mentre leggevo il libro.",
])
@needs_dictionary
def test_right_italian_is_no_slip(text):
    assert speech_slips.found(text) == []


def test_legare_for_leggere_only_in_a_talk_of_reading():
    line = "Da piccola legavo ogni sera prima di cena."
    assert [kind for kind, _, _ in speech_slips.found(line, heard="Quel romanzo ha dodici capitoli")] == \
        ["confused_verb"]
    assert speech_slips.found(line, heard="Ho cucinato un pane") == []


def test_a_group_chat_may_say_voi():
    assert speech_slips.found("Sì, certo, raccontatelo pure.", one_listener=False) == []


def _chat_loop(request: str = "") -> SimpleNamespace:
    agent = SimpleNamespace(answer_words_check=True)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), echo_request=request,
                           _config=SimpleNamespace(coding=False, stream_to_user=True), tool_log=[],
                           _ctx=SimpleNamespace(plan_mode=False, restricted=False, delegation_depth=0))


@needs_dictionary
def test_the_same_checks_run_on_a_chat_answer():
    answer = ("Grazie della domanda, sei molto gentile. Oggi la squadra ha giocato due partite, e il portiere sta "
              "davvero stanchissimo: domani fa una giornata di riposo e poi torna ad allenarsi.")
    assert "\"essere\"" in grammar_slips.note(_chat_loop("come stai oggi?"), answer)
    assert grammar_slips.note(_chat_loop(), "Grazie di cuore, è molto gentile da parte tua: oggi sono stanca.") == ""


# -- the one spoken to ----------------------------------------------------------------------------------------------------
@needs_dictionary
def test_the_formal_lei_with_an_adverb_before_che():
    assert formal_you.formal("Ciao! Immagino facilmente che debba cucinare per dodici ospiti.") == \
        ("Immagino facilmente che debba", "devi")
    assert formal_you.formal("Immagino facilmente che tu debba cucinare.") is None


def test_an_account_without_a_gender_is_spoken_to_in_neutral_words():
    from engine.agents.prompts.user_section import GENDER_LINES, UNKNOWN_GENDER, user_section

    def ctx(gender):
        return SimpleNamespace(user_display_name="Sam", user_gender=gender, restricted=False, memory_index="")
    assert UNKNOWN_GENDER in user_section(ctx("")) and GENDER_LINES["masculine"] in user_section(ctx("masculine"))
    assert UNKNOWN_GENDER not in user_section(ctx("masculine"))
