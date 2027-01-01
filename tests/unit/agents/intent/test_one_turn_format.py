"""
Launch report point 4 (T54 S1), engine/agents/intent/one_turn_format.py: a fixed reply asked in an earlier message
("reply only with OK") is named as expired in the turn note when this message asks no format; a format meant to last
is never touched; the setting off, an autonomous turn or a message asking a format again: no note.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.intent import one_turn_format as otf


class Store:
    def __init__(self, texts: list[str]):
        self.messages = [{"role": "user" if i % 2 == 0 else "assistant", "content": text} for i, text in enumerate(texts)]

    def list_messages(self, conversation_id):
        return list(self.messages)


def _settings(on: bool = True):
    return SimpleNamespace(agent=SimpleNamespace(one_turn_format_note=on))


REQUEST = SimpleNamespace(autonomous=False)


@pytest.mark.parametrize("text", ["Reply only with OK", "rispondi solo con OK", "Rispondimi soltanto sì o no",
                                  "only answer yes or no", "Say just the number"])
def test_one_turn_formats_are_seen(text):
    assert otf.fixed_format(text)


@pytest.mark.parametrize("text", ["From now on reply only in English", "Rispondi solo in italiano d'ora in poi",
                                  "Write a function that returns only even numbers", "What is a closure?"])
def test_lasting_formats_and_ordinary_requests_are_not(text):
    assert not otf.fixed_format(text)


def test_an_earlier_reply_only_ok_is_named_as_expired():
    store = Store(["Reply only with OK", "OK", "Now explain what a closure is"])
    assert otf.note(_settings(), REQUEST, "Now explain what a closure is", store, "c1") == otf.NOTE


def test_no_note_when_off_autonomous_lasting_or_asked_again():
    store = Store(["Reply only with OK", "OK", "Explain closures"])
    assert otf.note(_settings(False), REQUEST, "Explain closures", store, "c1") == ""
    assert otf.note(_settings(), SimpleNamespace(autonomous=True), "Explain closures", store, "c1") == ""
    assert otf.note(_settings(), REQUEST, "Again: reply only with OK", store, "c1") == ""
    lasting = Store(["From now on reply only with OK", "OK", "Explain closures"])
    assert otf.note(_settings(), REQUEST, "Explain closures", lasting, "c1") == ""
    assert otf.note(_settings(), REQUEST, "Explain closures", Store(["Hi", "Hello", "Explain closures"]), "c1") == ""


def test_this_turn_s_own_stored_message_is_not_an_earlier_one():
    store = Store(["Rispondi solo con OK"])
    assert otf.note(_settings(), REQUEST, "Rispondi solo con OK", store, "c1") == ""


def test_a_chat_that_cannot_be_read_gives_no_note():
    class Broken:
        def list_messages(self, conversation_id):
            raise RuntimeError("closed")

    assert otf.note(_settings(), REQUEST, "Explain closures", Broken(), "c1") == ""
