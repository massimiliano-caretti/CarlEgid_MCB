from text.words import unique_words


def test_unique():
    assert unique_words("a B a b c") == ["a", "b", "c"]
