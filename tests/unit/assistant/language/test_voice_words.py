"""engine/assistant/language/voice_words.py: the language a short text is written in."""

from __future__ import annotations

from engine.assistant.language import voice_words


def test_the_language_of_a_message():
    assert [voice_words.language_of(text) for text in ("the cat is on the table", "il gatto è sul tavolo", "zzz")] \
        == ["en", "it", ""]
