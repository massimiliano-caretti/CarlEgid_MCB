"""
engine/memory/self_statements.py, the owner's chats replayed (2026-10-19 / 2026-10-23):

  - her own dream, translated by the extractor ("User dreamed of a paper map ... golden river") is not a fact about him
    (no words in a row matched, so it was saved and for days she told him it was HIS dream);
  - his own dream and his own sleep are kept;
  - "carlegid mi puoi mandare una foto ... del tuo hobby": calling her by name does not make "the user's favorite hobby
    is photography ... of the assistant" a fact about him; a sentence of his ABOUT her ("CarlEgid è femminile") still may.
"""

from __future__ import annotations

from engine.memory.self_statements import self_statement

DREAM = {"type": "user", "description": "User's recent dream about a paper map and golden river.",
         "content": "User dreamed of a paper map dividing into two, floating on a golden river between mossy hills."}


def test_her_dream_translated_is_not_his():
    assert self_statement(DREAM, "dimmi un po che hai sognato ? hai fatto dei disegni ?",
                          "Ho sognato una mappa di carta che si divideva in due parti, galleggiando su un fiume dorato.")


def test_his_own_dream_and_sleep_are_kept():
    assert self_statement(DREAM, "stanotte ho sognato una mappa di carta su un fiume dorato", "Che bel sogno!") == ""
    sleep = {"type": "user", "description": "sleep", "content": "User sleeps badly because of work stress."}
    assert self_statement(sleep, "ho dormito male per il lavoro, e tu quanto hai dormito?",
                          "Io ho dormito tre ore.") == ""


def test_her_name_as_address_is_not_a_fact_about_him():
    hobby = {"type": "user", "description": "User hobbies",
             "content": "The user's favorite hobby is photography (implied by the request for a photo of the assistant)."}
    assert self_statement(hobby, "carlegid mi puoi mandare una foto di quando fai uno dei il tuo hobbi preferito", "Ecco.")
    named = {"type": "user", "description": "Name", "content": "The user wants the assistant called CarlEgid, feminine."}
    assert self_statement(named, "CarlEgid è femminile, ricordalo.", "Va bene.") == ""


def test_a_mood_read_into_the_user_is_not_a_fact_about_them():
    """Live 2026-10-24: "perchè ansiosa ?" asked about HER; her "Ti sento stanco e ansioso" became a user memory."""
    item = {"type": "user", "description": "Stato emotivo", "content": "L'utente è ansioso e stanco a causa dello stress."}
    assert self_statement(item, "perchè ansiosa ?", "Sono preoccupata. Ti sento stanco e ansioso perché sembri turbato.")
    assert self_statement(item, "sono molto stanco e ansioso per il lavoro", "Mi dispiace") == ""
    assert self_statement({"type": "user", "description": "x", "content": "Feels exhausted lately"},
                          "I've been really exhausted lately", "ok") == ""
