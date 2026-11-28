import os
import subprocess
from pathlib import Path

SCRIPT = Path("scripts/keep_newest.sh").resolve()


def make(folder: Path, name: str, age: int) -> Path:
    path = folder / name
    path.write_text(name)
    stamp = 1_700_000_000 - age * 60
    os.utime(path, (stamp, stamp))
    return path


def run(*args):
    return subprocess.run(["bash", str(SCRIPT), *map(str, args)], capture_output=True, text=True, timeout=30)


def test_keeps_the_newest_with_spaces(tmp_path):
    for age, name in enumerate(["new one.log", "b.log", "old file.log", "older.log", "oldest of all.log"]):
        make(tmp_path, name, age)
    assert run(tmp_path, 2).returncode == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.log", "new one.log"]


def test_default_three_and_other_files_untouched(tmp_path):
    for age, name in enumerate(["a.log", "b.log", "c.log", "d.log", "e.log"]):
        make(tmp_path, name, age)
    make(tmp_path, "notes.txt", 99)
    sub = tmp_path / "archive"
    sub.mkdir()
    make(sub, "kept.log", 100)
    assert run(tmp_path).returncode == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.log", "archive", "b.log", "c.log", "notes.txt"]
    assert (sub / "kept.log").exists()


def test_fewer_files_than_n(tmp_path):
    make(tmp_path, "only one.log", 0)
    assert run(tmp_path, 5).returncode == 0
    assert [p.name for p in tmp_path.iterdir()] == ["only one.log"]


def test_folder_with_spaces(tmp_path):
    folder = tmp_path / "my logs"
    folder.mkdir()
    for age, name in enumerate(["x.log", "y.log"]):
        make(folder, name, age)
    assert run(folder, 1).returncode == 0
    assert [p.name for p in folder.iterdir()] == ["x.log"]
