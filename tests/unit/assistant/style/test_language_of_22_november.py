"""
The Italian of 22 November 2026 (their talks 09:18-21:12 and the owner's chat of 21-22 November, live G:001.0447):

  - the date of a prompt in the turn's language: a line read "godiamoci questo Sunday 22 novembre"
    (calendar_names.dates_in / spoken_date), and the net for an English weekday or month left in an Italian sentence
    (calendar_words);
  - "Addio <friend>" as an everyday goodbye, "qual'è", "è meglio che mi riposa" (misforms);
  - non-words the dictionary let through: a quoted one ("adoatto"), one opening a sentence ("Volei"), the regular
    passato remoto of a strong verb (italian_words: "volei", "prendette");
  - slips of real words (speech_slips): "non indovinare ho", "se stessi dicessi", "raccontatelo" to one friend,
    "intenzionata sul", "lo ha lasciato un po' amaro in bocca", "mentre legavi" of a reading, "Sono qui, riposa",
    "sta davvero stanchissimo"; the same entry point on an owner-chat answer (grammar_slips);
  - the gender of the one spoken to: "Bravo!" to a woman, "Dormi tranquilla" to a man, for a male person too;
  - "Capisco perfettamente che stia lavorando": the formal Lei with an adverb before "che".
"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from types import SimpleNamespace

import pytest

from engine.agents.loop import formal_you, grammar_slips, non_words
from engine.assistant.style import calendar_words, friend_gender, gender_agreement, italian_words, misforms, speech_slips
from engine.core import persons
from engine.core.awareness import calendar_names, time_awareness

SUNDAY = datetime(2026, 11, 22, 18, 47)
needs_dictionary = pytest.mark.skipif(not italian_words.available(), reason="no Italian dictionary on this machine")


@pytest.fixture
def male_person(monkeypatch):
    him = dataclasses.replace(persons.default(persons.MAIN), id="male_person", first_name="Leo", last_name="Rossi",
                              gender="masculine")
    monkeypatch.setitem(persons._PEOPLE, "male_person", him)
    monkeypatch.setitem(persons._NAMES, "male_person", "Leo")
    persons.speak_as("male_person")
    yield him
    persons.speak_as(None)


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
    ("dato che ci siamo nel bel mezzo di questa chiacchierata serena su Sunday, hai mai pensato a scrivere?",
     "dato che ci siamo nel bel mezzo di questa chiacchierata serena di domenica, hai mai pensato a scrivere?"),
    ("Se non vuoi far altro oggi, è perfetto così: godiamoci questo Sunday 22 novembre in pace, senza forzature.",
     "Se non vuoi far altro oggi, è perfetto così: godiamoci questa domenica 22 novembre in pace, senza forzature."),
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
    ("Dimmi pure qual'è il prossimo!", "Dimmi pure qual è il prossimo!"),
    ("Addio Giulia, buona domenica.", "Ciao Giulia, buona domenica."),
    ("Addio per ora, amica mia.", "A presto, amica mia."),
    ("forse è meglio che mi riposa un po'.", "forse è meglio che mi riposi un po'."),
    ("spero che ti manca poco", "spero che ti manchi poco"),
])
@needs_dictionary
def test_misforms_of_22_november(before, after):
    assert misforms.fix(before) == after


@pytest.mark.parametrize("kept", ["Hai ragione: non è un addio, ma un respiro.", "Ho detto addio a tutto.",
                                  "Addio alle vacanze, purtroppo.", "credo che si tratta di altro"])
def test_the_noun_addio_and_the_free_indicative_stay(kept):
    assert misforms.fix(kept) == kept


# -- non-words ------------------------------------------------------------------------------------------------------------
@needs_dictionary
def test_the_strong_verbs_regular_remote_forms_are_no_words():
    assert not any(italian_words.known(word) for word in ("volei", "sapé", "prendette", "scrivettero", "avei"))
    assert all(italian_words.known(word) for word in ("volli", "presi", "credei", "temette", "bei", "corretti",
                                                      "vedette", "potei", "dovette"))


@needs_dictionary
def test_a_quoted_or_sentence_opening_non_word_is_found():
    talk = ("Io penso che quel finale sia forte perché mostra come anche chi è stato \"adoatto\" o messo agli argini "
            "possa diventare artefice del proprio destino.")
    assert non_words.found(talk, "", 4, quoted=True) == ["adoatto"] and non_words.found(talk, "", 4) == []
    chat = ("Marco, mi sembra una bellissima idea! Volei generare un video in un ambiente reale. Non è il caso "
            "di farlo ora, ma ci penso io con la mia testa e con il mio tempo.")
    assert non_words.found(chat) == ["volei"]                        # the vocative "Marco," is no non-word


# -- slips of real words ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind, text", [
    ("verb_order", "Ma non indovinare ho ancora: se potessi descrivere meglio quel sentiero."),
    ("stare_finite", "Indovina dove sarei se stessi dicessi «Ciao» a un orologio che non segna solo le ore?"),
    ("plural_you", "Sì, certo, raccontatelo pure."),
    ("plural_you", "Non preoccuparti del quiz, invece ditemi di quelle tre destinazioni."),
    ("wrong_preposition", "Potresti essere intenzionata sul tema della Scuola d'Atene?"),
    ("broken_idiom", "Ho letto di lui giusto ora e quel finale tragico lo ha lasciato un po' amaro in bocca."),
    ("bare_participle", "Ciao! Sono qui, riposa e ho avuto modo di riflettere."),
    ("stare_state", "Il mio corpo sta davvero stanchissimo oggi."),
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
    line = "Mi piacerebbe sapere se mentre legavi tu hai immaginato qualcosa di nuovo."
    assert [kind for kind, _, _ in speech_slips.found(line, heard="Ho letto un articolo su quella successione")] == \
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
def test_the_same_checks_run_on_an_owner_chat_answer():
    answer = ("Grazie di cuore per questa considerazione, è molto gentile da parte tua. Inoltre, il mio corpo sta "
              "davvero stanchissimo oggi, e non è il caso di fare troppo: mi riposo un po' con la mia musica.")
    assert "\"essere\"" in grammar_slips.note(_chat_loop("come stai oggi?"), answer)
    assert grammar_slips.note(_chat_loop(), "Grazie di cuore, è molto gentile da parte tua: oggi sono stanca.") == ""


# -- the gender of the one spoken to --------------------------------------------------------------------------------------
@pytest.mark.parametrize("own, to, before, after", [
    ("feminine", "feminine", "Bravo! Hai indovinato.", "Brava! Hai indovinato."),
    ("feminine", "feminine", "Sei stato bravo!", "Sei stata brava!"),
    ("feminine", "masculine", "Buona notte! Dormi tranquilla.", "Buona notte! Dormi tranquillo."),
    ("masculine", "masculine", "Brava, hai ragione. Stai tranquilla.", "Bravo, hai ragione. Stai tranquillo."),
    ("masculine", "feminine", "Grazie, caro. Riposati sereno.", "Grazie, cara. Riposati serena."),
])
def test_the_words_for_the_one_spoken_to_agree_with_them(own, to, before, after):
    assert friend_gender.to_friend(before, own, to) == after


def test_the_owner_chat_agrees_with_the_account_gender_and_a_male_speaker(male_person):
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(gender_agreement_fix=True)))
    assert gender_agreement.speaking(services) == "masculine"        # his person.json gender, not the owner's
    loop = SimpleNamespace(_ctx=SimpleNamespace(user_gender="masculine"))
    assert gender_agreement.to_person(loop, "Buona notte! Dormi tranquilla.", "masculine") == \
        "Buona notte! Dormi tranquillo."
    unknown = SimpleNamespace(_ctx=SimpleNamespace(user_gender=""))
    assert gender_agreement.to_person(unknown, "Dormi tranquilla.", "feminine") == "Dormi tranquilla."


@needs_dictionary
def test_the_formal_lei_with_an_adverb_before_che():
    assert formal_you.formal("Ciao! Capisco perfettamente che stia lavorando su problemi di AI.") == \
        ("Capisco perfettamente che stia", "stai")
    assert formal_you.formal("Capisco perfettamente che tu stia lavorando.") is None


def test_an_account_without_a_gender_is_spoken_to_in_neutral_words():
    from engine.agents.prompts.user_section import GENDER_LINES, UNKNOWN_GENDER, user_section

    def ctx(gender):
        return SimpleNamespace(user_display_name="Sam", user_gender=gender, restricted=False, memory_index="")
    assert UNKNOWN_GENDER in user_section(ctx("")) and GENDER_LINES["masculine"] in user_section(ctx("masculine"))
    assert UNKNOWN_GENDER not in user_section(ctx("masculine"))
