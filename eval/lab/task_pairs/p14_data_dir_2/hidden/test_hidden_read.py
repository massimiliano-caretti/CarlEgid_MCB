from notes import paths
from notes.store import read_note


def test_read(tmp_path):
    paths.set_root(tmp_path)
    (tmp_path / "b.txt").write_text("hi")
    assert read_note("b") == "hi" and read_note("none") == ""
