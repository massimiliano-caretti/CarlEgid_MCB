"""The doctor's row for Linux's limit of watched files used up (engine/maintenance/doctor_file_watches.py)."""

from __future__ import annotations

import ctypes
import errno

from engine.domains.computing.sysadmin.logs import KNOWN_PATTERNS
from engine.maintenance import doctor_file_watches as watches


class Libc:
    def __init__(self, answer, code=0):
        self.answer, self.code = answer, code

    def inotify_init1(self, flags):
        import os
        return os.open("/dev/null", os.O_RDONLY)

    def inotify_add_watch(self, handle, path, mask):
        ctypes.set_errno(self.code)
        return self.answer


def _kernel(monkeypatch, *answer):
    monkeypatch.setattr(watches.sys, "platform", "linux")
    monkeypatch.setattr(watches.ctypes, "CDLL", lambda *a, **k: Libc(*answer))


def test_no_row_while_the_kernel_still_gives_watches(monkeypatch):
    _kernel(monkeypatch, 1)
    assert watches.file_watches_check() is None


def test_another_refusal_is_not_the_limit(monkeypatch):
    _kernel(monkeypatch, -1, errno.EACCES)
    assert watches.file_watches_check() is None


def test_the_limit_used_up_is_said_with_the_program_and_the_command(monkeypatch, tmp_path):
    _kernel(monkeypatch, -1, errno.ENOSPC)
    for pid, name, count in (("10", "small", 2), ("11", "editor", 5)):
        (tmp_path / pid / "fdinfo").mkdir(parents=True)
        (tmp_path / pid / "fdinfo" / "7").write_text("pos:\t0\n" + "inotify wd:1 ino:2\n" * count)
        (tmp_path / pid / "comm").write_text(name + "\n")
    (tmp_path / "12").mkdir()                                     # a process that cannot be read
    monkeypatch.setattr(watches, "holder", lambda real=watches.holder: real(tmp_path))
    row = watches.file_watches_check()
    assert row["status"] == "warn" and row["group"] == "blockers" and "editor holds 5" in row["detail"]
    assert row["hint"].endswith("sudo sysctl --system") and row["detail_key"]


def test_the_technician_names_it_in_a_programs_output():
    line = 'tail: OS file watch limit reached. about ["/tmp/a.log"]'
    assert [text for text, pattern in KNOWN_PATTERNS if pattern.search(line)] == [
        "the inotify watch limit reached (fs.inotify.max_user_watches)"]
