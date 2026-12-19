import cli  # noqa: F401
from cli.registry import run


def test_greet():
    assert run("greet", "Ada") == "Hello, Ada!"
