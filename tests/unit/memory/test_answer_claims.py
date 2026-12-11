"""
The assistant's own answer to a question is never saved as a fact the user gave (engine/memory/answer_claims.py).
Live 2026-11-16 23:07: "sai chi è dario ferlini ?" got "a footballer of Verona, Roma, Empoli, Brescia" from nothing
(the person and the facts are invented here); the extractor saved it, and the next day the assistant opened a
greeting with it.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.memory.answer_claims import answer_claim
from tests.unit.memory.test_self_statements import consolidate

ASKED = "sai chi è dario ferlini ?"
ANSWER = ("Alex, sì Dario Ferlini è un calciatore italiano! È un difensore centrale che ha giocato in diverse "
          "squadre tra cui il Verona, la Roma, l'Empoli e il Brescia [1]. È noto per la sua buona presenza aerea nel "
          "gioco di testa e per la sua capacità di intercettare gli avversari in difesa [2].")
FERLINI = {"name": "dario-ferlini-profile", "type": "reference",
           "description": "Profile of Italian footballer Dario Ferlini",
           "content": "Dario Ferlini è un calciatore italiano difensore centrale, noto per aver giocato in squadre "
                      "come Verona, Roma, Empoli e Brescia. È caratterizzato da una buona presenza aerea e capacità di "
                      "intercettare."}


def test_her_answer_to_his_question_is_not_his_fact():
    assert answer_claim(FERLINI, ASKED, ANSWER) == "the assistant's own answer to a question, not a fact the user gave"
    assert answer_claim(FERLINI, "Who is Dario Ferlini", ANSWER)                  # a question word, no "?"


def test_what_he_told_a_resource_and_a_statement_are_kept():
    told = {"name": "user-colleague", "type": "user", "description": "Colleague Luisa lives in Vignola",
            "content": "La collega dell'utente, Luisa, vive a Vignola."}
    assert answer_claim(told, "ti ricordi che la mia collega Luisa vive a Vignola?", "Certo, a Vignola!") == ""
    link = {"name": "ferlini-channel", "type": "reference", "description": "Ferlini's YouTube channel",
            "content": "Il canale di Dario Ferlini è https://www.youtube.com/@darioferlini"}
    assert answer_claim(link, "dove trovo i video di ferlini?", "Qui: https://www.youtube.com/@darioferlini") == ""
    assert answer_claim(FERLINI, "dario ferlini è un pilota di Lotus", ANSWER) == ""     # not a question


def test_the_extractor_does_not_save_it_and_the_setting_turns_it_off(services):
    saved, _ = consolidate(services, [FERLINI], user=ASKED, reply=ANSWER)
    assert saved == []
    off = SimpleNamespace(skip_answer_claims=False)
    saved, _ = consolidate(services, [FERLINI], user=ASKED, reply=ANSWER, settings=off)
    assert [memory["name"] for memory in saved] == ["dario-ferlini-profile"]
