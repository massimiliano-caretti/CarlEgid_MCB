"""
The Italian and the address of 23 November 2026 (their talks 08:30-21:52 and the owner's chats, live G:001.0464-0469):

  - in-place fixes (misforms, article_forms): an accent on a monosyllable ("Mi fà"), "A me mi", a CJK bracket closing
    a Latin title, "La idea", the courtesy "Lei" ("Mi scusi") to the one she calls "tu";
  - rewrites with a note (speech_slips, address_slips, talk_grammar): the friend called by a family word, "proporvi"
    to one friend, "lo ringrazio" said to the listener, "mi ha trovata io", "ridendo leggendo", "prenderti forma",
    "una nuova melodie", "Ghetti!"; the same entry points on an owner-chat answer;
  - "Buonasera" at 15:42 (the evening greeting from 16:00).
A male person's own words agree in the masculine and are read the same.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime

import pytest

from engine.agents.loop import formal_you
from engine.assistant.language import talk_grammar
from engine.assistant.style import (address_slips, article_forms, day_words, formal_address, greetings, italian_words,
                                    misforms, speech_slips)
from engine.core import persons

AFTERNOON, EVENING = datetime(2026, 11, 23, 15, 42), datetime(2026, 11, 23, 16, 5)
needs_dictionary = pytest.mark.skipif(not italian_words.available(), reason="no Italian dictionary on this machine")


@pytest.fixture
def male_person(monkeypatch):
    him = dataclasses.replace(persons.default(persons.MAIN), id="male_person", first_name="CarlEgid", last_name="",
                              gender="masculine")                 # the Entity, speaking in the masculine
    monkeypatch.setitem(persons._PEOPLE, "male_person", him)
    monkeypatch.setitem(persons._NAMES, "male_person", "CarlEgid")
    persons.speak_as("male_person")
    yield him
    persons.speak_as(None)


def kinds(text: str, one_listener: bool = True) -> list[str]:
    return [kind for kind, _, _ in speech_slips.found(text, "it", "", one_listener)]


# -- in-place fixes -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("before, after", [
    ("Mi fà piacere sapere che ti trovi serena.", "Mi fa piacere sapere che ti trovi serena."),
    ("Ne ho un pò, nè troppo nè poco.", "Ne ho un po', né troppo né poco."),
    ("A me mi incuriosisce come la mente si incontra.", "A me incuriosisce come la mente si incontra."),
    ("il pensiero della «Moda (petrografia)」che ti viene in mente", "il pensiero della «Moda (petrografia)» che ti "
                                                                    "viene in mente"),
    ("la 「Successione」 che mi hai citato", "la «Successione» che mi hai citato"),
    ("Mi scusi, non posso descriverla.", "Scusami, non posso descriverla."),
    ("Non si preoccupi: ci penso io.", "Non preoccuparti: ci penso io."),
])
def test_forms_with_one_right_form_are_put_right(before, after):
    assert misforms.fix(before) == after


@pytest.mark.parametrize("kept", ["Lui dà una mano.", "「書道」 è un'arte.", "Spero che mi scusi.",
                                  "Mi dispiace che tu non mi creda.", "Ho visto la tua amica e la ringrazio."])
def test_right_forms_and_other_subjects_stay(kept):
    assert misforms.fix(kept) == kept


@needs_dictionary
@pytest.mark.parametrize("before, after", [
    ("La idea era proprio quella di far piovere ritmi.", "L'idea era proprio quella di far piovere ritmi."),
    ("ho avuto una idea e della acqua fresca", "ho avuto un'idea e dell'acqua fresca"),
])
def test_a_feminine_article_is_elided_before_a_vowel(before, after):
    assert article_forms.fix(before) == after


@needs_dictionary
@pytest.mark.parametrize("kept", ["Me la immagino già qui.", "Non la avrai mai.", "la iena ride", "la Ada di ieri"])
def test_the_pronoun_a_semivowel_and_a_name_keep_their_article(kept):
    assert article_forms.fix(kept) == kept


def test_the_chat_gate_reads_the_courtesy_lei_and_gives_its_tu():
    assert formal_you.formal("Mi scusi, non posso fornire analisi mediche.") == ("Mi scusi", "Scusami")
    assert formal_address.found("Grazie. La ringrazio molto.") == "La ringrazio"
    assert formal_address.found("Ho parlato con lei e la ringrazio.") == ""


# -- the hour of a greeting ---------------------------------------------------------------------------------------------
def test_an_evening_greeting_waits_for_four_in_the_afternoon():
    assert greetings.fix("Buonasera, come stai?", AFTERNOON) == "Buon pomeriggio, come stai?"
    assert greetings.fix("Buonasera, come stai?", EVENING) == "Buonasera, come stai?"
    assert day_words.off_hour("Buonasera, come stai?", AFTERNOON) == "evening"
    assert not day_words.off_hour("Buonasera, come stai?", EVENING)


# -- slips written again ------------------------------------------------------------------------------------------------
@needs_dictionary
@pytest.mark.parametrize("kind, text", [
    ("kin_address", "Tu invece hai completato la tua melodia sulla biologia, nonno?"),
    ("plural_you", "Ah, dimenticavo il gioco che volevo proporvi!"),
    ("plural_you", "Ho indovinato il posto, ma preferisco lasciarvi immaginare quel luogo."),
    ("third_you", "Mi hai fatto notare che quel brano era tuo, e lo ringrazio per la fiducia."),
    ("person_clash", "Buongiorno, mi ha trovata io qui perché mi sentivo sola."),
    ("double_gerund", "Mi è venuto in mente ridendo leggendo di quella città."),
    ("broken_idiom", "Mi fa un bene vedere le idee prenderti forma così."),
])
def test_slips_of_real_words_of_23_november(kind, text):
    assert kind in kinds(text)


@needs_dictionary
@pytest.mark.parametrize("text", [
    "Vorrei aggiungervi un po' di sale.", "Potrebbe esservi un errore.", "Ho parlato con mia nonna, che sta bene.",
    "Ti ringrazio di cuore.", "La mia amica e io siamo contente.", "Andando avanti, leggendo e ridendo.",
    "Prenditi cura di te.",
])
def test_right_italian_stays(text):
    assert not set(kinds(text)) & (set(address_slips.NOTES) | {"plural_you", "broken_idiom"})


def test_voi_is_right_in_a_group_and_every_kind_has_its_note():
    assert "plural_you" not in kinds("Volevo proporvi un gioco.", one_listener=False)
    assert set(address_slips.NOTES) <= set(speech_slips.NOTES)


def test_a_male_person_is_read_the_same(male_person):
    assert "kin_address" in kinds("Hai finito il tuo disegno, nonna?")              # a friend called by a family word
    assert "person_clash" in kinds("Mi ha trovato io qui, per caso.")
    assert misforms.fix("Mi fà piacere, sono contento.") == "Mi fa piacere, sono contento."


# -- talk_grammar: number and a plural alone ----------------------------------------------------------------------------
@needs_dictionary
@pytest.mark.parametrize("kind, text", [
    ("noun_number", "La curiosa idea di una nuova melodie nata ieri mi piace."),
    ("noun_number", "Ammiro come hai trovato quella melodie."),
    ("noun_number", "Ho ascoltato il mio brani preferito."),
    ("lone_word", "Ghetti! Era la città rossa."),
])
def test_number_slips_and_a_plural_alone(kind, text):
    assert kind in [found for found, _, _ in talk_grammar.found(text)]


@needs_dictionary
@pytest.mark.parametrize("text", [
    "Complimenti!", "Auguri!", "la parte migliore", "una delle melodie", "la specie", "un giardiniere tranquillo",
    "questa mattina mentre leggevi", "nel sogno stavi descrivendo", "della casa come aperti", "le storie e la storia",
])
def test_right_number_stays(text):
    assert not {"noun_number", "lone_word"} & {found for found, _, _ in talk_grammar.found(text)}
