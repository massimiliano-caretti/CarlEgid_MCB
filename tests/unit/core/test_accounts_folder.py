"""
engine/core/accounts_folder.py: the accounts' folder <data>/accounts, renamed at the start from its old name
Synthetic_Person. The rename moves the real folder and leaves a relative link under the old name (the previous
version reads the same files), a second run changes nothing, a start cut between its steps is finished at the next
one, both real folders are reported and never touched, and a filesystem that refuses links keeps the old folder, read
by the code under its old name. Temporary data folders only (real files, real links).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from engine.core import accounts_folder as folder

ACCOUNT = "sam_u1abcdef"


def _old_layout(data: Path) -> Path:
    """A data folder of the previous version: an account's saved voice and a legacy card, under the old name."""
    voice = data / folder.LEGACY_NAME / ACCOUNT / "media" / "voices" / "u1" / "mine.wav"
    voice.parent.mkdir(parents=True)
    voice.write_bytes(b"RIFF-old")
    card = data / folder.LEGACY_NAME / ACCOUNT / "Someone_Else_2026-11-06" / "person.json"
    card.parent.mkdir(parents=True)
    card.write_text('{"id": "someone"}', encoding="utf-8")
    return voice


def _tree(data: Path) -> dict[str, bytes | str]:
    return {str(path.relative_to(data)): (path.readlink().as_posix() if path.is_symlink() else
                                          path.read_bytes() if path.is_file() else "dir")
            for path in sorted(data.rglob("*"))}


def test_the_old_folder_is_moved_and_linked_under_its_old_name(tmp_path, caplog):
    voice = _old_layout(tmp_path)
    assert folder.root(tmp_path) == tmp_path / folder.LEGACY_NAME               # read there before the rename
    with caplog.at_level("INFO", logger="carlegid"):
        assert folder.migrate(tmp_path) == folder.MOVED
    accounts, legacy = tmp_path / folder.NAME, tmp_path / folder.LEGACY_NAME
    assert accounts.is_dir() and not accounts.is_symlink()
    assert legacy.is_symlink() and os.readlink(legacy) == folder.NAME            # relative: the folder may move
    assert legacy.resolve() == accounts.resolve()
    assert not os.path.lexists(tmp_path / folder.LINK_TEMP)
    assert folder.root(tmp_path) == accounts and folder.roots(tmp_path) == [accounts]
    assert folder.conflict(tmp_path) is None
    # the file the old layout wrote: at the new path, and at the old one (the previous version after a rollback)
    assert (accounts / voice.relative_to(legacy)).read_bytes() == b"RIFF-old"
    assert voice.read_bytes() == b"RIFF-old"
    assert "renamed to accounts" in caplog.text


def test_a_second_run_changes_nothing(tmp_path):
    _old_layout(tmp_path)
    folder.migrate(tmp_path)
    before = _tree(tmp_path)
    assert folder.migrate(tmp_path) == folder.DONE
    assert folder.migrate(tmp_path) == folder.DONE
    assert _tree(tmp_path) == before


def test_a_fresh_data_folder_gets_nothing(tmp_path):
    assert folder.migrate(tmp_path) == folder.NOTHING
    assert folder.migrate(tmp_path / "missing") == folder.NOTHING
    assert list(tmp_path.iterdir()) == [] and folder.root(tmp_path) == tmp_path / folder.NAME
    (tmp_path / folder.NAME).mkdir()                                            # a new installation's accounts/
    assert folder.migrate(tmp_path) == folder.NOTHING
    assert not os.path.lexists(tmp_path / folder.LEGACY_NAME)                   # no link made for it


def test_both_real_folders_are_reported_and_left_untouched(tmp_path, caplog):
    _old_layout(tmp_path)
    (tmp_path / folder.NAME / "other_u2" / "media").mkdir(parents=True)
    (tmp_path / folder.NAME / "other_u2" / "media" / "a.txt").write_text("new", encoding="utf-8")
    before = _tree(tmp_path)
    with caplog.at_level("WARNING", logger="carlegid"):
        assert folder.migrate(tmp_path) == folder.CONFLICT
    assert folder.migrate(tmp_path) == folder.CONFLICT
    assert _tree(tmp_path) == before                                            # nothing moved, merged or deleted
    assert folder.root(tmp_path) == tmp_path / folder.NAME                      # accounts/ is used
    assert folder.conflict(tmp_path) == (tmp_path / folder.LEGACY_NAME, tmp_path / folder.NAME)
    assert folder.roots(tmp_path) == [tmp_path / folder.NAME, tmp_path / folder.LEGACY_NAME]
    assert "nothing was moved or merged" in caplog.text


def test_a_filesystem_that_refuses_links_keeps_the_old_folder_read_by_its_name(tmp_path, monkeypatch):
    voice = _old_layout(tmp_path)
    before = _tree(tmp_path)

    def refused(*args, **kwargs):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(folder.os, "symlink", refused)
    assert folder.migrate(tmp_path) == folder.KEPT
    assert _tree(tmp_path) == before                                            # nothing moved
    assert folder.root(tmp_path) == tmp_path / folder.LEGACY_NAME               # the fallback
    assert (folder.root(tmp_path) / voice.relative_to(tmp_path / folder.LEGACY_NAME)).read_bytes() == b"RIFF-old"
    assert folder.conflict(tmp_path) is None
    monkeypatch.undo()                                                          # links allowed again (moved disk)
    assert folder.migrate(tmp_path) == folder.MOVED and folder.root(tmp_path) == tmp_path / folder.NAME


def test_a_failed_move_drops_its_link_and_keeps_the_old_folder(tmp_path, monkeypatch):
    _old_layout(tmp_path)
    before = _tree(tmp_path)
    real = os.replace

    def refused(source, target):
        if Path(source).name == folder.LEGACY_NAME:
            raise OSError(16, "Device or resource busy")
        real(source, target)

    monkeypatch.setattr(folder.os, "replace", refused)
    assert folder.migrate(tmp_path) == folder.KEPT
    assert _tree(tmp_path) == before and not os.path.lexists(tmp_path / folder.LINK_TEMP)


@pytest.mark.parametrize("cut_after", [1, 2])
def test_a_start_cut_between_the_steps_is_finished_at_the_next(tmp_path, cut_after):
    _old_layout(tmp_path)
    os.symlink(folder.NAME, tmp_path / folder.LINK_TEMP, target_is_directory=True)          # step 1
    if cut_after == 2:
        os.replace(tmp_path / folder.LEGACY_NAME, tmp_path / folder.NAME)                     # step 2
        assert folder.root(tmp_path) == tmp_path / folder.NAME
    assert folder.migrate(tmp_path) == folder.MOVED
    assert (tmp_path / folder.LEGACY_NAME).is_symlink() and _real(tmp_path / folder.NAME)
    assert not os.path.lexists(tmp_path / folder.LINK_TEMP)
    assert folder.migrate(tmp_path) == folder.DONE


def _real(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()
