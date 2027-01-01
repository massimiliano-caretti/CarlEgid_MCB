from textstats import word_count


def test_simple():
    assert word_count("one two  three") == 3
    assert word_count("") == 0


def test_hyphen_and_apostrophe():
    assert word_count("a well-known fact, don't forget") == 5
