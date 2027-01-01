from textstats import word_count


def test_separators():
    assert word_count("one two  three") == 3
    assert word_count("") == 0
    assert word_count("end. - start") == 2
    assert word_count("x1 y2") == 2
