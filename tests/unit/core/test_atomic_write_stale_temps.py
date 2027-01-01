"""A crash between fsync and rename leaves `.<name>.*.carlegid-tmp` beside the file (L6.1): the next write of that
file removes the stale ones, a fresh one (another writer right now) and other files' temporaries stay."""

from __future__ import annotations

import os
import time

from engine.core.atomic_write import STALE_TEMP_S, TEMP_SUFFIX, atomic_write, sweep_stale_temps


def test_the_next_write_removes_only_this_files_stale_temporaries(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("old\n")
    old = time.time() - STALE_TEMP_S - 5
    stale = tmp_path / f".app.py.k3j9{TEMP_SUFFIX}"
    fresh = tmp_path / f".app.py.zz11{TEMP_SUFFIX}"
    other = tmp_path / f".other.py.aa22{TEMP_SUFFIX}"
    for path in (stale, fresh, other):
        path.write_text("half")
    for path in (stale, other):
        os.utime(path, (old, old))
    atomic_write(target, "new\n")
    assert target.read_text() == "new\n"
    assert not stale.exists() and fresh.exists() and other.exists()


def test_the_sweep_never_follows_a_link_and_counts_what_it_removed(tmp_path):
    target = tmp_path / "notes.txt"
    keep = tmp_path / "keep.txt"
    keep.write_text("mine")
    link = tmp_path / f".notes.txt.l1nk{TEMP_SUFFIX}"
    link.symlink_to(keep)
    stale = tmp_path / f".notes.txt.s7a1{TEMP_SUFFIX}"
    stale.write_text("half")
    old = time.time() - STALE_TEMP_S - 5
    os.utime(stale, (old, old))
    assert sweep_stale_temps(target) == 1
    assert link.is_symlink() and keep.read_text() == "mine"
