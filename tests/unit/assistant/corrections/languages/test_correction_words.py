"""
The corrections' words of each other language (engine/assistant/corrections/languages/<code>.py, TODO_LIST R28.5),
switched on for the test only: every invented wrong sentence of a chat kind (a deflection, a denied sense) is caught
as its kind and its corrected wording passes, the sentences of KEEP deny no sense, and every language writes the same
corrections.
"""

from __future__ import annotations

import pytest

from engine.agents.loop import deflection
from engine.assistant.corrections import languages

CHAT = {"deflection", "sense_denial"}


@pytest.fixture
def switched_on():
    def switch(code: str):
        languages.configure([code])
        return languages.module(code)

    yield switch
    languages.configure([])


def _caught(kind: str, text: str, context: dict) -> bool:
    if kind == "deflection":
        return deflection.deflects(text, context["request"])
    return languages.any_hit("heard_nothing", text)


def _cases():
    for code in languages.PENDING:
        for kind, pairs in languages.module(code).EXAMPLES.items():
            if kind in CHAT:
                for wrong, right in pairs:
                    yield pytest.param(code, kind, wrong, right, id=f"{code}-{kind}-{wrong[:24]}")


@pytest.mark.parametrize("code, kind, wrong, right", list(_cases()))
def test_the_wrong_sentence_is_caught_and_its_correction_passes(switched_on, code, kind, wrong, right):
    context = switched_on(code).CONTEXT
    assert _caught(kind, wrong, context), wrong
    assert not _caught(kind, right, context), right


@pytest.mark.parametrize("code", languages.PENDING)
def test_what_stays_in_each_language(switched_on, code):
    words = switched_on(code)
    for sentence in words.KEEP:
        assert not languages.any_hit("heard_nothing", sentence), sentence


@pytest.mark.parametrize("code", languages.PENDING)
def test_every_language_writes_the_same_corrections(code):
    words = languages.module(code)
    assert set(words.WORDS) >= {"illness", "heat_body", "machine_body", "ending", "name_talk", "introduced", "denied",
                                "charged", "note_reply", "attributed", "ask_back", "asked", "heard_nothing"}
    assert set(words.WORDS) <= set(languages.KIND_OF) | {"charged", "attributed_after", "attributed_framed", "asked"}
    assert {"illness", "heat_body", "machine_body", "ending", "unasked", "misquote", "deflection"} \
        <= set(words.EXAMPLES)
    assert set(words.CONTEXT) == {"heard", "friend_said", "charged", "request"}         # no names
    assert "formal_you" in words.WORDS or code == "ja"        # Japanese has no "tu" / "vous" to tell apart
