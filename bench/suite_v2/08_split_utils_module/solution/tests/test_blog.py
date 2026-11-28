from blog.feed import pages
from blog.posts import Post, post_from_front_matter
from textkit import slugify


def test_slug_and_pages():
    posts = [Post("Ciao Mondo", "x"), Post("Perché sì", "y"), Post("Draft", "z", False), Post("Ultimo", "w")]
    assert slugify("Perché sì") == "perche-si"
    assert pages(posts) == [["ciao-mondo", "perche-si"], ["ultimo"]]


def test_front_matter():
    post = post_from_front_matter({"title": "T", "published": "no"}, "body")
    assert post.published is False
