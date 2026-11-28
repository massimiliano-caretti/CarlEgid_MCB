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
