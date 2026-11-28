"""The person greeted twice as two people (engine/assistant/style/self_addressee.py; live 2026-10-25, lfm2.5:24b)."""

from types import SimpleNamespace

from engine.assistant.style.self_addressee import fix, names_of


def test_the_live_answer_loses_only_the_name_part():
    said = "Grazie! Mi divertirò. Buona giornata a te, e a Alex."
    assert fix(said, ["Alex"]) == "Grazie! Mi divertirò. Buona giornata a te."
    assert fix("Have a nice day to you too, and to Alex!", ["Alex"]) == "Have a nice day to you too!"
    assert fix("Buona serata anche a te e anche a Alex", ["Alex"]) == "Buona serata anche a te"


def test_other_uses_of_the_name_and_other_people_stay():
    for text in ("Ciao Alex, buona giornata a te!", "Buona giornata a te e a Giulia.", "a te e a Massimo"):
        assert fix(text, ["Alex"]) == text
    assert fix("Buona giornata a te, e a Alex.", []) == "Buona giornata a te, e a Alex."


def test_the_owner_name_comes_from_the_user_name_memory():
    memory = SimpleNamespace(get_by_name=lambda name, user_id=None: {"content": "Alex"} if name == "user-name"
                             else None)
    loop = SimpleNamespace(_services=SimpleNamespace(long_term_memory=memory, users=None),
                           _ctx=SimpleNamespace(user_id=None))
    assert names_of(loop) == ["Alex"]
