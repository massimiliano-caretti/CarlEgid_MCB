"""The shared output-name helpers: new, non-clobbering names in a chat's outputs folder."""

from __future__ import annotations

from pathlib import Path

from engine.storage import output_names as names


def test_clean_stem_dotted_and_plain():
    assert names.clean_stem("../a b/c.txt", "x") == "a_b_c.txt"
    assert names.clean_stem("../a b/c.txt", "x", dots=False) == "a_b_c_txt"
    assert names.clean_stem("...", "fallback") == "fallback"
    assert names.clean_stem("abcdef", "x", limit=3) == "abc"
    assert names.clean_stem(" a ", "x", dots=False, strip=False) == "_a_"
    assert names.clean_stem("", "x", dots=False, strip=False) == "x"


def test_clean_stem_cuts_after_stripping():
    assert names.clean_stem("__" + "a" * 10, "x", limit=4, dots=False) == "aaaa"


def test_clean_suffix_never_carries_a_path():
    assert names.clean_suffix("/../.srt") == ".srt"
    assert names.clean_suffix(".v t t") == ".vtt"


def test_free_file_numbers_and_creates_the_folder(tmp_path: Path):
    folder = tmp_path / "out"
    first = names.free_file(folder, "a", ".txt")
    assert folder.is_dir() and first == folder / "a.txt"
    first.write_text("x")
    second = names.free_file(folder, "a", ".txt")
    assert second == folder / "a_2.txt"
    second.write_text("x")
    assert names.free_file(folder, "a", ".txt") == folder / "a_3.txt"


def test_free_file_separator_first_and_no_mkdir(tmp_path: Path):
    missing = tmp_path / "missing"
    assert names.free_file(missing, "a", ".txt", mkdir=False) == missing / "a.txt"
    assert not missing.exists()
    (tmp_path / "f.bak").write_text("x")
    assert names.free_file(tmp_path, "f.bak", "", separator=".", first=1) == tmp_path / "f.bak.1"
    (tmp_path / "s.yaml").write_text("x")
    assert names.free_file(tmp_path, "s", ".yaml", separator="-") == tmp_path / "s-2.yaml"


def test_unique_output_cleans_stem_and_suffix(tmp_path: Path):
    target = names.unique_output(tmp_path / "o", "../../evil name", "/../.srt", fallback="subtitles", safe_suffix=True)
    assert target == tmp_path / "o" / "evil_name.srt"
    assert names.unique_output(tmp_path, "///", ".png", fallback="preview") == tmp_path / "preview.png"
    long = names.unique_output(tmp_path, "b" * 200, ".pdf", fallback="document", limit=100)
    assert long.name == "b" * 100 + ".pdf"


def test_free_sibling(tmp_path: Path):
    path = tmp_path / "clip.mp4"
    assert names.free_sibling(path) == path
    path.write_text("x")
    assert names.free_sibling(path) == tmp_path / "clip_2.mp4"


def test_free_folder(tmp_path: Path):
    made = names.free_folder(tmp_path / "parent", "job")
    assert made.is_dir() and made.name == "job"
    again = names.free_folder(tmp_path / "parent", "job")
    assert again.name == "job_2" and again.is_dir()
    planned = names.free_folder(tmp_path / "parent", "job", create=False)
    assert planned.name == "job_3" and not planned.exists()


def test_free_stem_checks_every_suffix_and_extra(tmp_path: Path):
    (tmp_path / "song.pdf").write_text("x")
    assert names.free_stem(tmp_path, "song", [".cho", ".pdf"]) == "song_2"
    (tmp_path / "map_points.shp").write_text("x")
    assert names.free_stem(tmp_path, "map", (".shp",)) == "map"
    assert names.free_stem(tmp_path, "map", (".shp",), extras=("", "_points")) == "map_2"
    assert names.free_stem(str(tmp_path), "new", [".x"]) == "new"
