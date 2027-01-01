from slugkit import slugify, unique_slug


def test_unchanged_behaviour():
    assert slugify("Hello World") == "hello-world"
    assert slugify("a b c", separator="_") == "a_b_c"
    assert slugify("word " * 30, max_length=12) == "word-word"
    assert slugify("x" * 80, max_length=10) == "x" * 10
    assert slugify("!!!") == ""
    assert slugify("日本語 text") == "text"
    assert unique_slug("Hello", {"hello", "hello-2"}) == "hello-3"
