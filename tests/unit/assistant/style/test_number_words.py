"""engine/assistant/style/number_words.py: numbers written in words, Italian and English, read as numbers."""

from __future__ import annotations

import pytest

from engine.assistant.style import number_words


@pytest.mark.parametrize("words, value", [
    ("novantatré", 93), ("tre", 3), ("dieci", 10), ("tredici", 13), ("venti", 20), ("ventuno", 21), ("ventotto", 28),
    ("trentotto", 38), ("ventitré", 23), ("centoventi", 120), ("centotto", 108), ("centottanta", 180),
    ("duecento", 200), ("seicentotre", 603), ("trecentocinquantasette", 357), ("mille", 1000),
    ("milleduecento", 1200), ("duemila", 2000), ("duemilacinque", 2005), ("cinquemilatrecento", 5300),
])
def test_an_italian_number_is_one_word(words, value):
    assert number_words.number(words) == value


@pytest.mark.parametrize("words, value", [
    ("ninety-three", 93), ("one hundred and five", 105), ("two thousand and twenty", 2020), ("zero", 0),
    ("Twelve", 12),
])
def test_an_english_number_is_written_in_words_apart(words, value):
    assert number_words.number(words) == value


@pytest.mark.parametrize("words", ["", "cane", "un", "unmila", "ventiotto", "hundred", "and one", "one cat"])
def test_words_that_are_no_number_give_none(words):
    assert number_words.number(words) is None


def test_the_numbers_of_a_text_with_their_places():
    text = "La febbre a novantatré gradi, poi ninety-three and then one hundred and five; cane."
    found = number_words.numbers(text)
    assert [value for _, _, value in found] == [93, 93, 105]
    assert [text[start:end] for start, end, _ in found] == ["novantatré", "ninety-three", "one hundred and five"]
    assert number_words.numbers("") == [] and number_words.numbers(None) == []
