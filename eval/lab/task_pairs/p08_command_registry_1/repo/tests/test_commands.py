import cli  # noqa: F401
from cli.registry import run


def test_version():
    assert run("version") == "1.0"
