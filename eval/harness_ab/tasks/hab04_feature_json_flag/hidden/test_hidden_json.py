import json

from textcount.cli import main


def test_single_file_json(tmp_path, capsys):
    path = tmp_path / "a.txt"
    path.write_text("alpha beta\ngamma\n")
    assert main(["--json", str(path)]) == 0
    out = capsys.readouterr().out.strip()
    assert list(json.loads(out).items()) == [("lines", 2), ("words", 3), ("chars", 17)]


def test_several_files_json(tmp_path, capsys):
    first, second = tmp_path / "a.txt", tmp_path / "b.txt"
    first.write_text("x y\n")
    second.write_text("z\n\n")
    assert main([str(first), str(second), "--json"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [list(row) for row in rows] == [["file", "lines", "words", "chars"]] * 3
    assert rows[0] == {"file": str(first), "lines": 1, "words": 2, "chars": 4}
    assert rows[1] == {"file": str(second), "lines": 2, "words": 1, "chars": 3}
    assert rows[2] == {"file": "total", "lines": 3, "words": 3, "chars": 7}
