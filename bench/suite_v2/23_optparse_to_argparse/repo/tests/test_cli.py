from backup_tool.cli import main


def test_basic(capsys):
    assert main(["--source", "/data", "--dest", "/bk"]) == 0
    assert capsys.readouterr().out.strip() == "BACKUP: /data -> /bk (keep 7, exclude: none)"


def test_short_flags(capsys):
    assert main(["-s", "/a", "-d", "/b", "-k", "3", "-x", "*.tmp", "-x", "*.log", "-n"]) == 0
    assert capsys.readouterr().out.strip() == "DRY RUN: /a -> /b (keep 3, exclude: *.tmp, *.log)"


def test_missing_source():
    assert main(["--dest", "/bk"]) == 2
