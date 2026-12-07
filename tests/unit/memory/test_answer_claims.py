"""
The assistant's own answer to a question is never saved as a fact the user gave (engine/memory/answer_claims.py).
Live 2026-11-16 23:07: "sai chi è alberto ferlini ?" got "a footballer of Verona, Roma, Empoli, Brescia" from nothing
(he is a motorsport driver); the extractor saved it, and the next day the assistant opened "come stai spiegami bene" with it.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.memory.answer_claims import answer_claim
from tests.unit.memory.test_self_statements import consolidate

ASKED = "sai chi è alberto ferlini ?"
ANSWER = ("Alex, sì Alberto Ferlini è un calciatore italiano! È un difensore centrale che ha giocato in diverse "
          "squadre tra cui il Verona, la Roma, l'Empoli e il Brescia [1]. È noto per la sua buona presenza aerea nel "
          "gioco di testa e per la sua capacità di intercettare gli avversari in difesa [2].")
FERLINI = {"name": "alberto-ferlini-profile", "type": "reference", "description": "Profile of Italian footballer Alberto Ferlini",
         "content": "Alberto Ferlini è un calciatore italiano difensore centrale, noto per aver giocato in squadre come "
                    "Verona, Roma, Empoli e Brescia. È caratterizzato da una buona presenza aerea e capacità di "
                    "intercettare."}


def test_her_answer_to_his_question_is_not_his_fact():
    assert answer_claim(FERLINI, ASKED, ANSWER) == "the assistant's own answer to a question, not a fact the user gave"
    assert answer_claim(FERLINI, "Who is Alberto Ferlini", ANSWER)                  # a question word, no "?"


def test_what_he_told_a_resource_and_a_statement_are_kept():
    told = {"name": "user-sister", "type": "user", "description": "Sister Luisa lives in Vignola",
            "content": "La sorella dell'utente, Luisa, vive a Vignola."}
    assert answer_claim(told, "ti ricordi che mia sorella Luisa vive a Vignola?", "Certo, a Vignola!") == ""
    link = {"name": "ferlini-channel", "type": "reference", "description": "Ferlini's YouTube channel",
            "content": "Il canale di Alberto Ferlini è https://www.youtube.com/@albertoferlini"}
    assert answer_claim(link, "dove trovo i video di ferlini?", "Qui: https://www.youtube.com/@albertoferlini") == ""
    assert answer_claim(FERLINI, "alberto ferlini è un pilota di Lotus", ANSWER) == ""     # not a question


def test_the_extractor_does_not_save_it_and_the_setting_turns_it_off(services):
    saved, _ = consolidate(services, [FERLINI], user=ASKED, reply=ANSWER)
    assert saved == []
    off = SimpleNamespace(skip_answer_claims=False)
    saved, _ = consolidate(services, [FERLINI], user=ASKED, reply=ANSWER, settings=off)
    assert [memory["name"] for memory in saved] == ["alberto-ferlini-profile"]
