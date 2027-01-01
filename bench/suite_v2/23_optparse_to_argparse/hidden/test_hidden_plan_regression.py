from pathlib import Path

from backup_tool.cli import main
from backup_tool.core import Plan


def test_outputs(capsys):
    assert main(["--source", "/data", "--dest", "/bk"]) == 0
    assert main(["-s", "/a", "-d", "/b", "-k", "3", "-x", "*.tmp", "-x", "*.log", "-n"]) == 0
    assert main(["--source=/c", "--dest=/d", "--keep=12"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == ["BACKUP: /data -> /bk (keep 7, exclude: none)",
                     "DRY RUN: /a -> /b (keep 3, exclude: *.tmp, *.log)",
                     "BACKUP: /c -> /d (keep 12, exclude: none)"]


def test_plan():
    plan = Plan(Path("/a"), Path("/b"), 2, ["*.tmp"])
    assert plan.included(["a.txt", "b.tmp"]) == ["a.txt"]
