import argparse
import inspect

import backup_tool
import backup_tool.cli as cli
from backup_tool.cli import build_parser, main


def test_uses_argparse():
    source = inspect.getsource(cli)
    assert "optparse" not in source
    assert isinstance(build_parser(), argparse.ArgumentParser)


def test_version(capsys):
    assert main(["--version"]) == 0
    captured = capsys.readouterr()
    assert "backup-tool 1.4.0" in captured.out + captured.err
    assert backup_tool.__version__ == "1.4.0"


def test_usage_errors_return_2(capsys):
    assert main(["--source", "/a", "--dest", "/b", "--keep", "many"]) == 2
    assert main(["--source", "/a", "--dest", "/b", "--bogus"]) == 2
    assert main(["--dest", "/b"]) == 2
    assert main(["--source", "/a", "--dest", "/b", "--keep", "0"]) == 2


def test_help_mentions_options(capsys):
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    for flag in ("--source", "--dest", "--keep", "--exclude", "--dry-run", "--version"):
        assert flag in out
