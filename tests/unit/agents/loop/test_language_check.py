"""A final answer in another language than the person's (live 2026-10-25 00:08: "The self-portrait of CarlEgid has
been shown to you in the panel on the right." to "rigenera" in an Italian chat). Measured on the owner's 711 saved
answers: 11 flagged, all of them real (English answers to Italian messages and one Italian answer to English)."""

from __future__ import annotations

import pytest

from engine.agents.loop.language_check import wrong_language

SHOWN = "The self-portrait of CarlEgid has been shown to you in the panel on the right."


def test_the_live_answers_are_caught():
    assert wrong_language("rigenera", SHOWN, "it") == ("it", "en")
    assert wrong_language("carlegid cosa hai fatto nel frattempo prima ?",
                          "Alex, no further actions have been taken since our last exchange; I await your "
                          "next request.", "it") == ("it", "en")


@pytest.mark.parametrize("request_text, answer", [
    ("a voce buonanotte", "Le ore sono le 21:27 e siamo nel Regno Unito. Buonanotte..."),    # "Le" is not French
    ("no hai fatto uno screen del video devi usare la webcam", "Ho capito! Devo usare una funzione diversa."),
    ("[Callback the person asked for -- they did not type anything new] At 18:00", "Ecco la tua riflessione."),
    ("Repeat only the secret code word.", "What color do you believe the square.png contains?"),
    ("come stai oggi amica mia?", "Sto bene, grazie! Ho letto un articolo su The Guardian e mi è piaciuto."),
    ("rigenera", "Ok."),
])
def test_what_is_not_a_wrong_language(request_text, answer):
    assert wrong_language(request_text, answer, "it") is None


def test_an_interjection_is_the_persons_words():
    assert wrong_language("[Message sent while you were working] riprova, per favore fammi vedere il ritratto", SHOWN, "en") == \
        ("it", "en")


def test_her_poem_in_its_original_language_is_not_a_wrong_language():
    poem = ("Ecco l'originale:\n~~~\nOld halls sleep under Basilean light,\nWhere dust remembers the books we forgot.\n"
            "~~~")
    verses = ("Ecco la mia poesia:\n\nOld halls sleep under Basilean light,\nWhere dust remembers the books we forgot.\n"
              "A mouse moves silently on the shelf,\nWhile ghosts of exams wait to be told.")
    for answer in (poem, verses):
        assert wrong_language("fammi vedere il testo originale della tua poesia", answer, "it") is None


def test_a_short_french_question_is_french_not_the_interface_language():
    # F009 corpus 2026-12-01: only the "il" of "fera-t-il" was a listed word, so the request counted as Italian and the
    # right French answer would have been asked again in Italian
    request = "Quel temps fera-t-il demain à Londres ? Réponds en deux phrases."
    english = ("Tomorrow in London it will be mostly overcast with a high of 9°C, and there is a chance of showers "
               "in the evening for the whole city.")
    french = ("Demain à Londres, le temps sera couvert avec un maximum de 9 °C. Il y a un risque d'averses dans la "
              "soirée, mais pas plus.")
    assert wrong_language(request, english, "it") == ("fr", "en")
    assert wrong_language(request, french, "it") is None


RIALTO = ("\"The Rialto Bridge is the oldest of the four bridges spanning the Grand Canal in Venice. It has been "
          "rebuilt several times since 1173 and is now a significant tourist attraction in the city.\"")
RIALTO_EN = ("The Rialto Bridge is the oldest of the four bridges over the Grand Canal in Venice; it was first built "
             "in 1173 and has been rebuilt several times.")


def test_a_quoted_english_text_does_not_make_the_request_english():
    # F009 corpus 2026-12-01: the quoted passage made the request English, so an English summary passed
    assert wrong_language("Riassumi in italiano questo testo: " + RIALTO, RIALTO_EN, "it") == ("it", "en")
    assert wrong_language("Riassumi in italiano questo testo: " + RIALTO,
                          "Il ponte di Rialto è il più antico dei quattro ponti sul Canal Grande ed è stato "
                          "ricostruito più volte dal 1173.", "it") is None
    # too few words of the person's own outside the quote: the whole request decides, as before
    assert wrong_language("Cosa vuol dire " + RIALTO, RIALTO_EN, "it") is None


@pytest.mark.parametrize("request_text", [
    "Scrivimi una breve mail in inglese per spostare la riunione a giovedì",
    "Traduci questo paragrafo: la riunione è spostata a giovedì alle quindici",
    "Rispondimi in English, per favore, così la giro al collega",
])
def test_an_answer_in_the_language_asked_for_is_not_wrong(request_text):
    english = ("Hi team, the meeting has been moved to Thursday at 3 pm. Please let me know if this works for you "
               "and thank you for your patience.")
    assert wrong_language(request_text, english, "it") is None
