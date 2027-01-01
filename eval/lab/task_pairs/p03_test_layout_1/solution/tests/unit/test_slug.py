from text.slug import slugify, truncate_slug


def test_slugify():
    assert slugify("Hello World") == "hello-world"


def test_truncate():
    assert truncate_slug("hello-big-world", 9) == "hello-big"
