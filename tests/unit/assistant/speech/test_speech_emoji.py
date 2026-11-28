"""
Emoji are never read aloud (owner 2026-11-11, engine/assistant/speech/text_to_speech.py markdown_to_speech_text):
pictographs, skin tones, flags, tag sequences, ZWJ families, variation selectors and keycap marks go; letters of any
script, digits, punctuation, currency signs, ©, ™ and arrows stay.
"""

from __future__ import annotations

import pytest

from engine.assistant.speech.text_to_speech import markdown_to_speech_text


@pytest.mark.parametrize(("text", "spoken"), [
    ("Ciao! 😊 Come stai?", "Ciao! Come stai?"),
    ("👍🏽 ok", "ok"),                                              # skin tone
    ("Bandiera 🇮🇹 e 🏴\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F fine", "Bandiera e fine"),
    ("famiglia 👨‍👩‍👧 sì", "famiglia sì"),                # ZWJ sequence
    ("tasto 1️⃣", "tasto 1"),                              # a keycap's digit stays
    ("❤️ ☀️ ✨ 🚀 🫠", ""),
])
def test_emoji_are_not_read(text, spoken):
    assert markdown_to_speech_text(text) == spoken


def test_letters_digits_punctuation_and_symbols_stay():
    text = "Costa 12,50 € (£ $) ©2026 ™ ‼ x → y; Привет 你好 こんにちは ñ ü #3"
    assert markdown_to_speech_text(text) == text


def test_text_faces_are_not_read_and_times_stay():
    from engine.assistant.speech.text_to_speech import markdown_to_speech_text

    assert markdown_to_speech_text("Fatto :) ;-) :D <3 xD ^_^", "it") == "Fatto"
    assert markdown_to_speech_text("Sono le 10:30, punto 8) fatto.", "it") == "Sono le 10:30, punto 8) fatto."
    assert markdown_to_speech_text("Dixie, Xdock e DPI", "it") == "Dixie, Xdock e DPI"
