"""
engine/memory/self_statements.py on a story the assistant told and on its name (every sentence is invented):

  - a story told as its own dream, translated by the extractor, is not a fact about the user (no words in a row match);
  - the user's own dream and own sleep are kept;
  - a drawing asked by calling the assistant by name does not make "the user's favorite hobby is ..." a fact about the
    user; a sentence of the user's ABOUT it ("CarlEgid è un programma") still may.
"""

from __future__ import annotations

from engine.memory.self_statements import self_statement

DREAM = {"type": "user", "description": "User's recent dream about a library of clocks.",
         "content": "User dreamed of a library full of clocks, each one ticking in a different language."}


def test_a_dream_the_assistant_told_is_not_the_users():
    assert self_statement(DREAM, "raccontami che hai sognato, dai",
                          "Ho sognato una biblioteca piena di orologi, e ognuno batteva le ore in una lingua diversa.")


def test_the_users_own_dream_and_sleep_are_kept():
    assert self_statement(DREAM, "ho sognato una biblioteca piena di orologi", "Che bel sogno!") == ""
    sleep = {"type": "user", "description": "sleep", "content": "User sleeps badly because of the street noise."}
    assert self_statement(sleep, "ho dormito male per il rumore della strada, e tu quanto hai dormito?",
                          "Io ho dormito due ore.") == ""


def test_the_assistants_name_as_address_is_not_a_fact_about_the_user():
    hobby = {"type": "user", "description": "User hobbies",
             "content": "The user's favorite hobby is drawing (implied by the request for a drawing of the assistant)."}
    assert self_statement(hobby, "carlegid fammi un disegno del tuo passatempo", "Ecco.")
    named = {"type": "user", "description": "Name", "content": "The user calls the assistant CarlEgid, a program."}
    assert self_statement(named, "CarlEgid è un programma, ricordalo.", "Va bene.") == ""


def test_a_mood_read_into_the_user_is_not_a_fact_about_them():
    """A question about ITS mood: the mood its answer reads into the user is no memory of the user."""
    item = {"type": "user", "description": "Stato emotivo", "content": "L'utente è annoiato e distratto a causa della pioggia."}
    assert self_statement(item, "perchè annoiata ?", "Piove da ore. Ti sento annoiato e distratto come me.")
    assert self_statement(item, "sono annoiato e distratto per la pioggia", "Passerà") == ""
    assert self_statement({"type": "user", "description": "x", "content": "Feels exhausted lately"},
                          "I've been really exhausted lately", "ok") == ""
