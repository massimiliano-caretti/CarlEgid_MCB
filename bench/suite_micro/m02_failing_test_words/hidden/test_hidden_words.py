from textstats import word_count


def test_hyphen_and_apostrophe():
    assert word_count("a well-known fact, don't forget") == 5
    assert word_count("state-of-the-art") == 1


def test_any_alphabet():
    assert word_count("perché è così") == 3
    assert word_count("Ærøskøbing straße") == 2
