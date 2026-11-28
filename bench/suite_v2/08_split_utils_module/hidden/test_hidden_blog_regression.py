import pytest

from blog.feed import pages
from blog.posts import Post
from textkit import chunked, parse_bool, slugify, truncate


def test_functions_unchanged():
    assert slugify("  Hello,  World!! ") == "hello-world"
    assert truncate("una frase abbastanza lunga", 24) == "una frase abbastanza…"
    assert truncate("una frase abbastanza lunga da tagliare", 20) == "una frase abbastanz…"
    assert truncate("corta", 20) == "corta"
    assert parse_bool("Sì") is True and parse_bool("off") is False and parse_bool(True) is True
    with pytest.raises(ValueError):
        parse_bool("forse")
    assert list(chunked(range(5), 2)) == [[0, 1], [2, 3], [4]]
    with pytest.raises(ValueError):
        list(chunked([1], 0))


def test_blog_unchanged():
    posts = [Post(f"Post {i}", "testo " * 20) for i in range(3)]
    assert pages(posts, 2) == [["post-0", "post-1"], ["post-2"]]
    assert posts[0].excerpt(12) == "testo testo…"
