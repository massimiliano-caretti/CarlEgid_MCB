"""An edit made while a run's deletion snapshot is open (tests in the background, a server) is a normal edit."""

from __future__ import annotations

import os

import pytest

from engine.core.atomic_write import AtomicWriteError, atomic_write, remove_file, replace_problem
from engine.security.guards import deletion_net as dn


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text("old\n")
    (root / "pkg" / "__init__.py").write_text("import os\n")
    return root


def snap(root, tmp_path, name="store"):
    snapshot = dn.take_snapshot([root], tmp_path / name)
    assert snapshot.complete and snapshot.linked
    return snapshot


def test_an_edit_during_a_run_is_written_and_kept(project, tmp_path):
    file = project / "pkg" / "a.py"
    first, second = snap(project, tmp_path), snap(project, tmp_path, "other")     # two runs at once: three names
    assert file.stat().st_nlink == 3 and replace_problem(file) is None
    atomic_write(file, "new\n")
    for snapshot in (first, second):
        assert not dn.settle(snapshot).anything
    assert file.read_text() == "new\n" and file.stat().st_nlink == 1


def test_the_old_content_stays_in_the_snapshot(project, tmp_path):
    file = project / "pkg" / "a.py"
    snapshot = snap(project, tmp_path)
    atomic_write(file, "new\n")
    assert open(snapshot.entries[str(file)].copy).read() == "old\n"
    dn.discard(snapshot)


def test_a_hard_link_of_the_user_is_still_refused(project, tmp_path):
    file = project / "pkg" / "a.py"
    os.link(file, tmp_path / "elsewhere.py")
    assert "2 names" in replace_problem(file)
    snapshot = snap(project, tmp_path)
    with pytest.raises(AtomicWriteError, match="hard-linked"):
        atomic_write(file, "new\n")
    dn.discard(snapshot)
    assert file.read_text() == "old\n"


def test_two_names_inside_the_project_are_still_refused_during_a_run(project, tmp_path):
    file = project / "pkg" / "a.py"
    os.link(file, project / "pkg" / "b.py")
    snapshot = snap(project, tmp_path)
    assert replace_problem(file)
    dn.discard(snapshot)


def test_a_file_emptied_by_an_edit_stays_empty_one_emptied_by_the_run_comes_back(project, tmp_path):
    kept, lost = project / "pkg" / "__init__.py", project / "pkg" / "a.py"
    snapshot = snap(project, tmp_path)
    atomic_write(kept, "")
    lost.unlink()
    lost.write_text("")                                     # the command replaced it with an empty file
    outcome = dn.settle(snapshot)
    assert kept.read_text() == "" and lost.read_text() == "old\n" and outcome.restored == [str(lost)]


def test_a_snapshot_that_ends_while_a_file_is_written_does_not_stop_the_write(project, tmp_path, monkeypatch):
    file = project / "pkg" / "a.py"
    snapshot = snap(project, tmp_path)
    real, done = os.fsync, []

    def ends_now(fd):
        if not done:
            done.append(1)
            dn.discard(snapshot)
        return real(fd)

    monkeypatch.setattr(os, "fsync", ends_now)
    atomic_write(file, "new\n")
    assert done and file.read_text() == "new\n"


def test_nothing_is_remembered_after_a_run(project, tmp_path):
    from engine.security.guards import snapshot_names
    before = dict(snapshot_names._held)
    dn.settle(snap(project, tmp_path))
    dn.discard(snap(project, tmp_path))
    assert snapshot_names._held == before


def test_a_file_removed_on_purpose_stays_removed_one_deleted_by_the_run_comes_back(project, tmp_path):
    ours, lost = project / "pkg" / "__init__.py", project / "pkg" / "a.py"
    snapshot = snap(project, tmp_path)
    remove_file(ours)
    lost.unlink()
    outcome = dn.settle(snapshot)
    assert not ours.exists() and lost.read_text() == "old\n" and outcome.restored == [str(lost)]


def test_a_folder_moved_to_the_trash_during_a_run_stays_there(project, tmp_path):
    from engine.storage.trash import Trash
    snapshot = snap(project, tmp_path)
    entry = Trash(tmp_path / "trash").keep(project / "pkg", reason="asked")
    assert entry is not None and not dn.settle(snapshot).anything
    assert not (project / "pkg").exists()


def test_a_move_to_the_trash_that_fails_leaves_the_protection_on(project, tmp_path, monkeypatch):
    from engine.storage import trash
    snapshot = snap(project, tmp_path)
    file = project / "pkg" / "a.py"

    def no_room(*args, **kwargs):
        raise OSError("another disk")

    monkeypatch.setattr(trash.os, "rename", no_room)
    assert trash.Trash(tmp_path / "trash", copy_bytes=1).keep(file) is None and file.exists()
    monkeypatch.undo()
    file.unlink()                                           # now the command deletes it
    assert dn.settle(snapshot).restored == [str(file)] and file.read_text() == "old\n"


def test_a_file_written_again_after_its_removal_is_protected_again(project, tmp_path):
    file = project / "pkg" / "a.py"
    snapshot = snap(project, tmp_path)
    remove_file(file)
    atomic_write(file, "again\n")
    file.unlink()
    assert dn.settle(snapshot).restored == [str(file)]


def test_undo_of_a_turn_during_a_run_is_not_undone(project, tmp_path):
    from engine.coding.workspace.checkpoints import CheckpointStore
    store = CheckpointStore(tmp_path / "points")
    number = store.begin("chat", "turn")
    new = project / "pkg" / "new.py"
    store.save_original("chat", new, None)
    atomic_write(new, "x = 1\n")
    snapshot = snap(project, tmp_path)                       # the tests start with the new file there
    store.restore("chat", number)
    assert not dn.settle(snapshot).anything and not new.exists()
