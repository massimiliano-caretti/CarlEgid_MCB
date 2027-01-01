"""
Italian slips of a small model and the way it addresses the person:

  - in-place fixes (misforms, article_forms): an accent on a monosyllable, a pronoun said twice, a CJK bracket closing
    a Latin title, "La idea", the courtesy "Lei" ("Mi scusi") to a person called "tu";
  - rewrites with a note (speech_slips, address_slips): "proporvi" to one
    listener, "lo ringrazio" said to the listener, "io" with "lei", "ridendo leggendo", "prenderti forma"; the same
    entry points on a chat answer;
  - "Buonasera" in the afternoon (the evening greeting from 16:00).
"""

from __future__ import annotations

from datetime import datetime

import pytest

from engine.agents.loop import formal_you
from engine.assistant.style import (address_slips, article_forms, formal_address, greetings, italian_words,
                                    misforms, speech_slips)

AFTERNOON, EVENING = datetime(2026, 11, 23, 15, 42), datetime(2026, 11, 23, 16, 5)
needs_dictionary = pytest.mark.skipif(not italian_words.available(), reason="no Italian dictionary on this machine")


def kinds(text: str, one_listener: bool = True) -> list[str]:
    return [kind for kind, _, _ in speech_slips.found(text, "it", "", one_listener)]


# -- in-place fixes -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("before, after", [
    ("Il treno và a Parma e stà partendo.", "Il treno va a Parma e sta partendo."),
    ("Ne ho un pò, nè troppo nè poco.", "Ne ho un po', né troppo né poco."),
    ("A noi ci serve una scala più lunga.", "A noi serve una scala più lunga."),
    ("la voce «Moda (petrografia)」che hai aperto ieri", "la voce «Moda (petrografia)» che hai aperto ieri"),
    ("la 「Successione」 che mi hai citato", "la «Successione» che mi hai citato"),
    ("Mi scusi, non posso descriverla.", "Scusami, non posso descriverla."),
    ("Non si preoccupi: ci penso io.", "Non preoccuparti: ci penso io."),
])
def test_forms_with_one_right_form_are_put_right(before, after):
    assert misforms.fix(before) == after


@pytest.mark.parametrize("kept", ["Lui dà una mano.", "「書道」 è un'arte.", "Spero che mi scusi.",
                                  "Temo che lei non mi dica tutto.", "Ho visto la tua amica e la ringrazio."])
def test_right_forms_and_other_subjects_stay(kept):
    assert misforms.fix(kept) == kept


@needs_dictionary
@pytest.mark.parametrize("before, after", [
    ("La idea era proprio quella di piantare tulipani.", "L'idea era proprio quella di piantare tulipani."),
    ("ho avuto una idea e della acqua fresca", "ho avuto un'idea e dell'acqua fresca"),
])
def test_a_feminine_article_is_elided_before_a_vowel(before, after):
    assert article_forms.fix(before) == after


@needs_dictionary
@pytest.mark.parametrize("kept", ["Ve la affettano al banco.", "Non la avrai mai.", "la iena ride", "la Ada di ieri"])
def test_the_pronoun_a_semivowel_and_a_name_keep_their_article(kept):
    assert article_forms.fix(kept) == kept


def test_the_chat_gate_reads_the_courtesy_lei_and_gives_its_tu():
    assert formal_you.formal("Mi scusi, non posso aprire quel file.") == ("Mi scusi", "Scusami")
    assert formal_address.found("Grazie. La ringrazio molto.") == "La ringrazio"
    assert formal_address.found("Ho parlato con lei e la ringrazio.") == ""


# -- the hour of a greeting ---------------------------------------------------------------------------------------------
def test_an_evening_greeting_waits_for_four_in_the_afternoon():
    assert greetings.fix("Buonasera, come stai?", AFTERNOON) == "Buon pomeriggio, come stai?"
    assert greetings.fix("Buonasera, come stai?", EVENING) == "Buonasera, come stai?"


# -- slips written again ------------------------------------------------------------------------------------------------
@needs_dictionary
@pytest.mark.parametrize("kind, text", [
    ("plural_you", "Ah, ecco la ricetta che volevo proporvi!"),
    ("plural_you", "Conosco il finale, ma preferisco lasciarvi immaginare la scena."),
    ("third_you", "Mi hai prestato la bicicletta per due giorni, e lo ringrazio per la fiducia."),
    ("person_clash", "Buongiorno, mi ha trovata io qui perché pioveva forte."),
    ("double_gerund", "Ho rovesciato il caffè ridendo leggendo di quel gatto."),
    ("broken_idiom", "Che bello vedere i progetti prenderti forma così."),
])
def test_slips_of_real_words(kind, text):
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


def test_the_masculine_forms_are_read_the_same():
    assert "person_clash" in kinds("Mi ha trovato io qui, per caso.")
    assert misforms.fix("Mi fà piacere, sono contento.") == "Mi fa piacere, sono contento."
