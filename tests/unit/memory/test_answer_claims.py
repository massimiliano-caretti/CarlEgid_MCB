"""
The assistant's own answer to a question is never saved as a fact the user gave (engine/memory/answer_claims.py).
The case: a question about a bridge gets a wrong answer from nothing, and the extractor would save it as known (the
bridge and its facts are invented).
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.memory.answer_claims import answer_claim
from tests.unit.memory.test_self_statements import consolidate

ASKED = "sai cos'è il ponte Arvenio ?"
ANSWER = ("Certo, il ponte Arvenio è un ponte coperto in legno! Ha quattro campate e unisce i paesi di Lorvino, "
          "Castelmaro, Pievana e Rocchetta [1]. È famoso per il tetto di scandole di larice e per la piccola "
          "cappella dipinta a metà del percorso [2].")
BRIDGE = {"name": "arvenio-bridge", "type": "reference",
           "description": "Description of the covered bridge Arvenio",
           "content": "Il ponte Arvenio è un ponte coperto in legno con quattro campate tra i paesi di Lorvino, "
                      "Castelmaro, Pievana e Rocchetta. È famoso per il tetto di scandole di larice e per la "
                      "cappella dipinta."}


def test_the_answer_to_a_question_is_not_the_users_fact():
    assert answer_claim(BRIDGE, ASKED, ANSWER) == "the assistant's own answer to a question, not a fact the user gave"
    assert answer_claim(BRIDGE, "What is the ponte Arvenio", ANSWER)                  # a question word, no "?"


def test_what_the_user_told_a_resource_and_a_statement_are_kept():
    told = {"name": "user-colleague", "type": "user", "description": "Colleague Luisa lives in Vignola",
            "content": "La collega dell'utente, Luisa, vive a Vignola."}
    assert answer_claim(told, "ti ricordi che la mia collega Luisa vive a Vignola?", "Certo, a Vignola!") == ""
    link = {"name": "arvenio-page", "type": "reference", "description": "The bridge's page",
            "content": "La pagina del ponte Arvenio è https://example.org/arvenio"}
    assert answer_claim(link, "dove trovo le foto del ponte?", "Qui: https://example.org/arvenio") == ""
    assert answer_claim(BRIDGE, "il ponte arvenio è stato demolito", ANSWER) == ""     # not a question


def test_the_extractor_does_not_save_it_and_the_setting_turns_it_off(services):
    saved, _ = consolidate(services, [BRIDGE], user=ASKED, reply=ANSWER)
    assert saved == []
    off = SimpleNamespace(skip_answer_claims=False)
    saved, _ = consolidate(services, [BRIDGE], user=ASKED, reply=ANSWER, settings=off)
    assert [memory["name"] for memory in saved] == ["arvenio-bridge"]
