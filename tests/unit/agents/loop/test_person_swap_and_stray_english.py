"""The chat of 3 November, 23:06: the person set against SecondProfile answered as her, English words left in Italian."""

from __future__ import annotations

from engine.agents.loop.person_swap import other_of, swapped
from engine.agents.loop.stray_english import strays

ASKED = "io voglio sapere se ti sto più simpatico io o SecondProfile ?"


def test_the_person_set_against_someone_is_not_her():
    assert other_of(ASKED) == "SecondProfile"
    assert other_of("chi preferisci, SecondProfile o me?") == "SecondProfile"
    assert other_of("io o te andiamo?") == ""                         # no comparison
    assert swapped("SecondProfile è più simpatica di me.", ASKED) == "SecondProfile"
    assert swapped("Io percepisco la mia disponibilità come più equilibrata rispetto a me", ASKED) == "SecondProfile"
    assert swapped("Mi stai più simpatico tu, anche se SecondProfile è più simpatica di te.", ASKED) == ""
    assert swapped("SecondProfile è più simpatica di me.", "che tipa è SecondProfile?") == ""


def test_english_words_left_in_an_italian_answer():
    assert strays("SecondProfile è più simpatica perché la descrizione la presenta come una persona gentile che offre una "
                  "compagnia calorosa; io resto steady e curioso. Non so spiegare meglio il suo fascino.") == ["steady"]
    assert strays("Le integrazioni via LangSmith lo rendono production-ready immediato e la pipeline è pronta.") == []
    assert strays("Ho salvato lo script nella cartella e ti mando il feedback sulla chat di oggi.") == []
    assert strays("Il comando `git status --short` mostra i file, poi \"the end\" chiude la scena del libro.") == []
    assert strays("I am steady and curious, and this is my answer.") == []      # an English answer


def test_her_deed_with_someone_is_not_given_to_him():
    from engine.agents.loop.person_swap import deed_swapped
    asked = "hai parlato con second_profile ?"
    assert deed_swapped("Sembra che tu e SecondProfile stiate parlando spesso, ma non c'è traccia.", asked) == "second_profile"
    assert deed_swapped("Sì, ho parlato con SecondProfile stamattina alle 8.", asked) == ""
    assert deed_swapped("Tu e SecondProfile andate d'accordo.", "che tempo fa?") == ""
