from notes import paths
from notes.store import write_note


def test_write(tmp_path):
    paths.set_root(tmp_path)
    write_note("a", "x")
    assert (tmp_path / "a.txt").read_text() == "x"
