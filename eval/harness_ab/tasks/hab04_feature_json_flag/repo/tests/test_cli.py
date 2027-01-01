from textcount.cli import main


def test_one_file(tmp_path, capsys):
    path = tmp_path / "a.txt"
    path.write_text("one two\nthree\n")
    assert main([str(path)]) == 0
    assert capsys.readouterr().out == f"      2       3      14 {path}\n"
