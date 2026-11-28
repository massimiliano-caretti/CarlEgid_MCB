"""
Her use of the person's name (engine/assistant/style/name_use.py, engine/agents/prompts/user_section.py SPARING).

The owner, 2026-11-17: his name in every answer is boring and unnatural, fine now and then or at the start. Live chat
00000000: seven answers in a row opened "Alex, ...".
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.prompts import user_section
from engine.assistant.style import name_use

LIVE = ["Alex, che percorso affascinante! 🎓", "Che bello sapere che hai passato una serata tranquilla, Alex.",
        "Alex, è perfetto continuare domani."]


def _store(answers):
    return SimpleNamespace(last_answers=lambda conversation_id, count: [(text, "") for text in answers[-count:]])


def test_the_name_in_her_last_answers_asks_for_an_answer_without_it():
    note = name_use.name_note(_store(LIVE), "c1", "Alex")
    assert note == name_use.NOTE.format(name="Alex")


def test_after_answers_without_it_the_name_is_free_again():
    quiet = [*LIVE, "Certo, ecco il piano.", "Fatto: il test passa.", "Va bene, domani allora."]
    assert name_use.name_note(_store(quiet), "c1", "Alex") == ""
    assert name_use.name_note(_store([]), "c1", "Alex") == ""                  # a new chat may greet by name


def test_whole_words_only_and_nothing_without_a_name_or_a_chat():
    assert name_use.name_note(_store(["Il Maxi-schermo è pronto"]), "c1", "Max") == ""
    assert name_use.name_note(_store(["ok, max!"]), "c1", "Max")                         # any case
    assert name_use.name_note(_store(LIVE), None, "Alex") == ""
    assert name_use.name_note(_store(LIVE), "c1", "") == ""
    broken = SimpleNamespace(last_answers=lambda *a: (_ for _ in ()).throw(RuntimeError("db")))
    assert name_use.name_note(broken, "c1", "Alex") == ""                      # an extra never fails a turn


def test_the_name_comes_from_the_account_else_from_the_memory_index():
    assert name_use.first_name("Alex Example") == "Alex"
    assert name_use.first_name("", "- [user] user-name - Alex") == "Alex"
    assert name_use.first_name(None, "") == ""


def test_the_prompt_says_sparingly_for_the_account_and_for_the_owner_at_his_computer():
    account = user_section.user_section(SimpleNamespace(user_display_name="Alex", user_gender="",
                                                        restricted=False, memory_index=""))
    owner = user_section.user_section(SimpleNamespace(user_display_name="", user_gender="", restricted=False,
                                                      memory_index="- [user] user-name - Alex"))
    for text in (account, owner):
        assert "sparingly" in text and "when it is natural" not in text
    assert "Alex. Use their name sparingly" in owner and ".." not in owner
