from slugkit import slugify, unique_slug


def test_basic():
    assert slugify("Hello World") == "hello-world"
    assert slugify("  Multiple   spaces -- and dashes ") == "multiple-spaces-and-dashes"


def test_separator_and_length():
    assert slugify("a b c", separator="_") == "a_b_c"
    assert slugify("word " * 30, max_length=12) == "word-word"


def test_unique():
    assert unique_slug("Hello", {"hello", "hello-2"}) == "hello-3"


def test_accented_titles():
    assert slugify("Crème brûlée à la française") == "creme-brulee-a-la-francaise"
    assert slugify("Perché è così") == "perche-e-cosi"
    assert slugify("Ærøskøbing straße") == "aeroskobing-strasse"
