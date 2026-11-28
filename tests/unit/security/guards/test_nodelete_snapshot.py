"""
Deletion guard, dynamic layer (engine/security/guards/deletion_net.py): the hard-link snapshot of the user's trees and what
settle() repairs after a command; the trash (engine/storage/trash.py) and its retention; the measured cost on a
realistic tree (20 000 files).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from engine.security.guards import deletion_net as dn
from engine.storage.trash import Trash


@pytest.fixture()
def tree(tmp_path):
    project = tmp_path / "project"
    (project / "src" / "pkg").mkdir(parents=True)
    (project / "src" / "pkg" / "a.py").write_text("A = 1\n")
    (project / "src" / "pkg" / "b.py").write_text("B = 2\n")
    (project / "data.csv").write_text("a,b\n1,2\n")
    (project / "docs").mkdir()
    (project / "docs" / "guide.md").write_text("# guide\n")
    os.symlink("data.csv", project / "link.csv")
    (project / "__pycache__").mkdir()
    (project / "__pycache__" / "a.cpython.pyc").write_bytes(b"\x00compiled")
    store = tmp_path / "data" / "deletion_snapshots"
    store.mkdir(parents=True)
    return project, store


def snapshot(project, store, **kwargs):
    kwargs.setdefault("skip", ["__pycache__", ".git"])
    return dn.take_snapshot([project], store, **kwargs)


def test_unapproved_deletes_are_restored(tree):
    project, store = tree
    snap = snapshot(project, store)
    assert snap.complete and snap.linked == 4                     # 4 files (+ folders, a link)
    os.remove(project / "data.csv")
    shutil.rmtree(project / "src")
    os.unlink(project / "link.csv")
    outcome = dn.settle(snap)
    assert (project / "data.csv").read_text() == "a,b\n1,2\n"
    assert (project / "src" / "pkg" / "a.py").read_text() == "A = 1\n"
    assert os.readlink(project / "link.csv") == "data.csv"
    assert str(project / "data.csv") in outcome.restored and "RESTORED" in outcome.note()
    assert not snap.store.exists()                                    # the snapshot is CarlEgid's own: removed


def test_a_build_that_only_regenerates_caches_is_not_disturbed(tree):
    project, store = tree
    snap = snapshot(project, store)
    shutil.rmtree(project / "__pycache__")                            # rebuilt by Python: never snapshotted
    (project / "__pycache__").mkdir()
    (project / "__pycache__" / "b.cpython.pyc").write_bytes(b"new")
    (project / "build").mkdir()
    (project / "build" / "out.o").write_bytes(b"o")
    outcome = dn.settle(snap, note_new=lambda paths: None)
    assert not outcome.anything and outcome.note() == ""
    assert not (project / "__pycache__" / "a.cpython.pyc").exists()


def test_moves_inside_the_tree_are_allowed_and_own_files_are_not_restored(tree):
    project, store = tree
    snap = snapshot(project, store)
    os.rename(project / "docs" / "guide.md", project / "src" / "guide.md")
    os.remove(project / "data.csv")
    outcome = dn.settle(snap, owned=lambda path: path.name == "data.csv")      # e.g. created by CarlEgid this turn
    assert outcome.moved and not (project / "docs" / "guide.md").exists()
    assert not (project / "data.csv").exists() and not outcome.restored


def test_approved_deletes_go_to_the_trash_and_come_back(tree, tmp_path):
    project, store = tree
    trash = Trash(tmp_path / "data" / "trash", days=30)
    snap = snapshot(project, store)
    shutil.rmtree(project / "src")
    os.remove(project / "data.csv")
    approved = dn.Approved(paths=[project / "src"])
    outcome = dn.settle(snap, approved=approved,
                        keep_in_trash=lambda original, staged: trash.keep(original, from_copy=staged) is not None)
    assert not (project / "src").exists()                              # approved: not restored
    assert (project / "data.csv").exists()                             # not approved: restored
    assert outcome.trashed == [str(project / "src")]
    (entry,) = trash.list()
    assert entry["original"] == str(project / "src") and entry["kind"] == "folder"
    assert trash.restore(entry["id"]) == str(project / "src")
    assert (project / "src" / "pkg" / "b.py").read_text() == "B = 2\n"
    assert trash.list() == []


def test_emptied_files(tree):
    project, store = tree
    snap = snapshot(project, store)
    # Replaced by an empty file (new inode): the snapshot keeps the old content
    (project / "docs" / "new").write_text("")
    os.replace(project / "docs" / "new", project / "docs" / "guide.md")
    # Emptied in place (same inode): the hard link shares the emptied data, reported as lost
    with open(project / "data.csv", "w"):
        pass
    outcome = dn.settle(snap)
    assert (project / "docs" / "guide.md").read_text() == "# guide\n"
    assert outcome.emptied_lost == [str(project / "data.csv")]
    assert "NOT recoverable" in outcome.note()


def test_copies_on_another_file_system_and_limits(tree):
    project, store = tree
    too_many = snapshot(project, store, max_files=3)
    assert not too_many.complete and "more than 3" in too_many.reason and not too_many.store.exists()
    # Simulate another disk: hard links impossible, the copy budget decides
    original_link = os.link

    def no_link(*args, **kwargs):
        raise OSError(18, "Invalid cross-device link")

    os.link = no_link
    try:
        copied = snapshot(project, store, max_bytes=10_000)
        assert copied.complete and copied.copied_bytes > 0
        with open(project / "data.csv", "w"):
            pass                                                          # emptied in place: the COPY still has it
        outcome = dn.settle(copied)
        assert (project / "data.csv").read_text() == "a,b\n1,2\n" and str(project / "data.csv") in outcome.restored
        small = snapshot(project, store, max_bytes=4)
        assert not small.complete and "too large" in small.reason
    finally:
        os.link = original_link


def test_ignored_build_folders_are_skipped_only_when_git_ignores_them(tree):
    project, store = tree
    (project / "build").mkdir()
    (project / "build" / "x.o").write_bytes(b"o")
    (project / "dist").mkdir()
    (project / "dist" / "keep.txt").write_text("not ignored: the user's")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / ".gitignore").write_text("build/\n")
    snap = snapshot(project, store)
    assert str(project / "dist" / "keep.txt") in snap.entries
    assert str(project / "build" / "x.o") not in snap.entries
    dn.discard(snap)


def test_the_snapshot_never_lives_inside_a_watched_tree(tmp_path):
    """A project that contains CarlEgid's data folder (CarlEgid opened as the project): copies stay outside it."""
    project = tmp_path / "carlegid_checkout"
    (project / "data").mkdir(parents=True)
    (project / "test_x.py").write_text("def test_x(): pass\n")
    outside = tmp_path / "elsewhere"
    snap = dn.take_snapshot([project], [project / "data" / "deletion_snapshots", outside], skip=[".git"],
                            excluded=[project / "data"])
    assert snap.complete and not snap.store.is_relative_to(project) and snap.store.is_relative_to(outside)
    dn.discard(snap)
    assert not outside.exists() or not any(outside.iterdir())


def test_trash_retention_and_empty(tmp_path):
    trash = Trash(tmp_path / "trash", days=30)
    old = tmp_path / "old.txt"
    old.write_text("old")
    entry = trash.keep(old, reason="approved")
    assert entry is not None and not old.exists()
    day = tmp_path / "trash" / entry.day
    day.rename(tmp_path / "trash" / "2020-01-01")                    # an entry from long ago
    recent = tmp_path / "recent.txt"
    recent.write_text("recent")
    trash.keep(recent)
    assert trash.purge_expired() == 1
    assert [e["original"] for e in trash.list()] == [str(recent)]
    # A name taken again: restored next to it, nothing overwritten
    recent.write_text("a new file with the same name")
    restored = trash.restore(trash.list()[0]["id"])
    assert restored != str(recent) and Path(restored).read_text() == "recent"
    assert recent.read_text() == "a new file with the same name"
    other = tmp_path / "other.txt"
    other.write_text("x")
    trash.keep(other)
    assert trash.empty() == 2 and trash.list() == []


def test_cost_on_a_realistic_tree(tmp_path, capsys):
    """20 000 files in 400 folders (+ caches skipped): snapshot and settle stay well bounded (no data copied)."""
    project = tmp_path / "big"
    for folder in range(400):
        target = project / f"pkg{folder}"
        target.mkdir(parents=True)
        for index in range(50):
            (target / f"m{index}.py").write_text("x = 1\n")
    (project / "node_modules" / "dep").mkdir(parents=True)
    for index in range(2000):
        (project / "node_modules" / "dep" / f"f{index}.js").write_text("1")
    store = tmp_path / "data" / "snaps"
    store.mkdir(parents=True)
    started = time.monotonic()
    snap = dn.take_snapshot([project], store, skip=["node_modules", ".git"])
    taken = time.monotonic() - started
    os.remove(project / "pkg7" / "m3.py")
    started = time.monotonic()
    outcome = dn.settle(snap)
    settled = time.monotonic() - started
    assert snap.complete and snap.linked == 20_000 and snap.copied_bytes == 0
    assert outcome.restored == [str(project / "pkg7" / "m3.py")]
    with capsys.disabled():
        print(f"\n[deletion snapshot cost] 20000 files: snapshot {taken:.2f}s, settle {settled:.2f}s "
              f"(python {sys.version_info.major}.{sys.version_info.minor})")
    assert taken < 20 and settled < 20                               # generous bound: slow disks / CI machines
