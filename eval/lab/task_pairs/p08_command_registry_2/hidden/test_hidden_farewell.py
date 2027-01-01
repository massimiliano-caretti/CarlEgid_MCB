import cli  # noqa: F401
from cli.registry import run


def test_farewell():
    assert run("farewell", "Ada") == "Goodbye, Ada."
    assert run("greet", "Ada") == "Hello, Ada!"
