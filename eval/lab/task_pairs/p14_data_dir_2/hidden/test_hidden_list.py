from notes import paths
from notes.store import list_notes, write_note


def test_list(tmp_path):
    paths.set_root(tmp_path)
    write_note("b", "1")
    write_note("a", "2")
    assert list_notes() == ["a", "b"]
