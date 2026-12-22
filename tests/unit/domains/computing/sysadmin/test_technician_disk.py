"""
The Linux technician's disk space case (DI26 extensions, engine/domains/computing/sysadmin/technician/disk*.py):
recorded df / journalctl / apt / snap outputs and recorded folder sizes (the measurements are replaced: nothing of this
machine is read), what takes the space ranked by how much of the NEEDED space it gives back, the typed cleanups.

  - parsers: the mount of a path (the longest one), full (95%, or less than min(1 GiB, 10%) free), apt-get -s
    autoremove, dpkg-query sizes, disabled snap revisions, a path the request names;
  - the causes told apart: a big journal and apt's cache on a full root (root: the owner's exact command, never run
    by CarlEgid), /boot full of old kernels (autoremove of the simulated list, its undo reinstalls them), a deleted
    file still held open (end_process through sys_fix), inodes exhausted, the user's own files (LISTED: no action,
    never deleted), nothing full (no fault);
  - no cleanup ever names a user file: every typed action is of system caches;
  - the verification keeps the SAME file system and says "resolved and verified" only when it is no longer full.
"""

from __future__ import annotations

import pytest

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import disk, disk_rules, probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DIAGNOSED, NO_FAULT, NOT_RESOLVED, RESOLVED, Case)
from tests.support.samples import technician_cases_samples as S
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner

GIB, MIB = S.GIB, 1024 ** 2
TARGET = {"label": "Ubuntu 24.04 amd64", "distro": "ubuntu", "like": ["debian"], "kernel": "6.8.0-49-generic"}
SIZES = {"/var/cache/apt/archives": int(2.5 * GIB), "/var/lib/systemd/coredump": 20 * MIB,
         "/home/owner/.local/share/Trash": 3 * GIB, "/home/owner/.cache": 2 * GIB}
CHILDREN = {"/": [("home", 60 * GIB), ("usr", 14 * GIB), ("var", 10 * GIB), ("snap", 6 * GIB)],
            "/boot": [("initrd.img-6.8.0-31-generic", 70 * MIB), ("vmlinuz-6.8.0-31-generic", 14 * MIB)]}
SNAPS = {"/var/lib/snapd/snaps/core22_1122.snap": 80 * MIB, "/var/lib/snapd/snaps/firefox_4173.snap": 300 * MIB}


@pytest.fixture()
def runner(monkeypatch):
    fake = FakeRunner([])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", fake.which)
    monkeypatch.setattr(disk, "folder_size", lambda fs, path, seconds=2.0: SIZES.get(path))
    monkeypatch.setattr(disk, "biggest", lambda fs, path, seconds: (CHILDREN.get(path, []), True,
                                                                    [("/var/log/syslog", 2 * GIB)]
                                                                    if path == "/var/log" else []))
    monkeypatch.setattr(disk, "file_size", lambda fs, path: SNAPS.get(path))
    return fake


def _table(df=None, inodes=None):
    return [("df -P -T -k", df or S.df(), 0), ("df -P -i", inodes or S.df_inodes(), 0),
            ("journalctl --disk-usage", S.JOURNAL_DISK_USAGE, 0), ("apt-get -s autoremove", S.APT_AUTOREMOVE, 0),
            ("Installed-Size", S.AUTOREMOVE_SIZES, 0), ("linux-image-[0-9]*", S.KERNELS, 0),
            ("snap list --all", S.SNAP_LIST_ALL, 0)]


def _run(tmp_path, request="il disco è pieno, aiutami a liberare spazio", earlier=None, **fs):
    (tmp_path / "var/log").mkdir(parents=True, exist_ok=True)
    case = Case("disk", target=dict(TARGET), data={"request": request})
    seen = disk.collect(case, S.case_fs(tmp_path, **fs), request, {}, earlier or {})
    disk_rules.diagnose(case, seen)
    if earlier:
        disk_rules.verify(case, earlier)
    return case, seen


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def test_parsers_and_helpers():
    from engine.domains.computing.sysadmin.disks import parse_df

    rows = parse_df(S.df(), True)
    assert disk.mount_of(rows, "/boot/efi/EFI")["mount"] == "/boot/efi"
    assert disk.mount_of(rows, "/bootstrap")["mount"] == "/" and disk.mount_of(rows, "/boot")["mount"] == "/boot"
    root = disk.mount_of(rows, "/home/owner")
    assert disk.is_full(root) and not disk.is_full(disk.mount_of(rows, "/boot"))
    assert disk.is_full({"size": 2 * GIB, "used": int(1.85 * GIB), "free": int(0.15 * GIB)})    # 7% free of 2 GiB
    assert disk.parse_autoremove(S.APT_AUTOREMOVE) == ["linux-image-6.8.0-31-generic",
                                                       "linux-modules-6.8.0-31-generic"]
    assert disk.parse_installed_sizes(S.AUTOREMOVE_SIZES)["linux-modules-6.8.0-31-generic"] == 120 * MIB
    assert disk.parse_disabled_snaps(S.SNAP_LIST_ALL) == [{"name": "core22", "revision": "1122"},
                                                          {"name": "firefox", "revision": "4173"}]
    assert disk.requested_path("/boot is full") == "/boot" and disk.requested_path("disk full") == ""


# --------------------------------------------------------------------------- #
# The causes
# --------------------------------------------------------------------------- #

def test_full_root_ranks_what_takes_the_space_and_never_touches_user_files(tmp_path, runner):
    runner.table = _table()
    case, seen = _run(tmp_path)
    assert case.state_of("space") == ABSENT and case.data["mount"] == "/" and seen.need > 6 * GIB
    causes = {h.cause: h for h in case.hypotheses}
    assert case.top.cause == "journal_large" and case.outcome == DIAGNOSED
    assert set(causes) >= {"journal_large", "apt_cache", "snap_revisions", "autoremove", "user_data", "logs_large"}
    assert case.top.action["command"] == "sudo journalctl --vacuum-size=500M" and case.top.action["needs_root"]
    assert 'call sys_fix {"action": "vacuum_journal", "size": "500M"}' in case.next_step
    assert "system's own password dialog (polkit" in case.next_step and case.data["failed_check"] == "space"
    assert causes["apt_cache"].action["command"] == "sudo apt-get clean"
    assert causes["apt_cache"].action["via_args"] == {"action": "clean_package_cache", "manager": "apt"}
    assert "technician's kit is kept apart" in causes["apt_cache"].action["undo"]
    assert causes["snap_revisions"].action["command"] == "sudo snap remove firefox --revision=4173"
    assert causes["snap_revisions"].action["via_args"] == {"action": "remove_package", "manager": "snap",
                                                           "package": "firefox", "revision": "4173"}
    user = causes["user_data"]
    assert user.action is None and any("never deleted" in text for text in user.against)
    assert any("the trash: 3.0 GB" in text or "the trash: 3.0 GiB" in text for text in user.evidence)
    for item in case.hypotheses:                      # no typed action ever names a user file
        command = (item.action or {}).get("command", "")
        assert "/home" not in command and "Trash" not in command and "rm " not in command
    assert "logrotate" in causes["logs_large"].tells_apart and causes["logs_large"].action is None
    started = [line.split() for line in runner.calls]
    assert started and all(probes.refusal(argv) == "" for argv in started)


def test_boot_full_of_old_kernels_proposes_the_simulated_autoremove(tmp_path, runner):
    runner.table = _table(df=S.df(root_used_share=0.5, boot_used_share=0.97))
    case, _ = _run(tmp_path, "/boot is full and the update fails")
    assert case.data["mount"] == "/boot" and case.top.cause == "autoremove" and case.top.score == 85
    action = case.top.action
    assert action["command"] == "sudo apt-get autoremove --purge -y"      # what sys_fix autoremove_packages runs
    assert action["via_args"] == {"action": "autoremove_packages", "manager": "apt"}
    assert action["undo"] == "sudo apt-get install linux-image-6.8.0-31-generic linux-modules-6.8.0-31-generic"
    assert "old kernels among them" in " ".join(case.top.evidence)


def test_a_deleted_file_still_open_is_freed_through_sys_fix(tmp_path, runner):
    runner.table = _table()
    deleted = [{"pid": 4242, "name": "recorder", "path": "/var/tmp/capture.raw", "size": 9 * GIB, "own": True}]
    case, _ = _run(tmp_path, deleted=deleted)
    assert case.state_of("deleted_open") == ABSENT and case.top.cause == "deleted_open"
    assert case.top.action["via_args"] == {"action": "end_process", "pid": 4242}
    assert "deleted /var/tmp/capture.raw" in case.top.action["effect"]


def test_inodes_exhausted_with_free_bytes(tmp_path, runner):
    runner.table = _table(df=S.df(root_used_share=0.5), inodes=S.df_inodes(0.97))
    case, _ = _run(tmp_path, "no space left on device but df shows free space")
    assert case.state_of("space") == CONFIRMED and case.state_of("inodes") == ABSENT
    assert case.top.cause == "inodes_full" and case.data["failed_check"] == "inodes"


def test_nothing_full_is_no_fault(tmp_path, runner):
    runner.table = _table(df=S.df(root_used_share=0.5))
    case, _ = _run(tmp_path)
    assert case.outcome == NO_FAULT and case.hypotheses == []


def test_verification_keeps_the_same_file_system(tmp_path, runner):
    earlier = {"cause": "journal_large", "failed_check": "space", "case": {"data": {"mount": "/"}}}
    runner.table = _table(df=S.df(root_used_share=0.80, boot_used_share=0.97))   # /boot is fuller now
    case, _ = _run(tmp_path, "check again", earlier=earlier)
    assert case.data["mount"] == "/" and case.state_of("space") == CONFIRMED and case.outcome == RESOLVED
    runner.table = _table(df=S.df(root_used_share=0.96))
    still, _ = _run(tmp_path, "check again", earlier=earlier)
    assert still.outcome == NOT_RESOLVED
