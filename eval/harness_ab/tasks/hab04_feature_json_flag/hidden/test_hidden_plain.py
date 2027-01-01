from textcount.cli import main


def test_plain_output_unchanged(tmp_path, capsys):
    first, second = tmp_path / "a.txt", tmp_path / "b.txt"
    first.write_text("x y\n")
    second.write_text("z\n\n")
    assert main([str(first), str(second)]) == 0
    assert capsys.readouterr().out == (f"      1       2       4 {first}\n      2       1       3 {second}\n"
                                       "      3       3       7 total\n")
