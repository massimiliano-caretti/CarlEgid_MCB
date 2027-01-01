"""engine/core/platform/hardware_faults.py: the machine's fault counters, read without rights, unknown as None."""

from __future__ import annotations

import asyncio
import json

from engine.core.platform import hardware_faults as faults

UNKNOWN = {"errors": None, "failing": None}


def test_the_edac_counters_are_summed_and_none_without_the_driver(tmp_path):
    assert faults.linux_memory(tmp_path) == {"errors": None, "uncorrected": None}
    for name, ce, ue in (("mc0", "2", "0"), ("mc1", "3", "1")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "ce_count").write_text(ce)
        (tmp_path / name / "ue_count").write_text(ue)
    (tmp_path / "mc2").mkdir()
    (tmp_path / "mc2" / "ce_count").write_text("not a number")
    assert faults.linux_memory(tmp_path) == {"errors": 6, "uncorrected": 1}


def test_only_fixed_physical_disks_are_listed(tmp_path):
    for name, removable in (("sda", "0"), ("sdb", "1"), ("nvme0n1", "0"), ("loop0", "0"), ("sda1", "0")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "removable").write_text(removable)
    (tmp_path / "vda").mkdir()                                       # no "removable" file: not listed
    assert faults.linux_disks(tmp_path) == ["nvme0n1", "sda"]


def test_a_smart_report_gives_the_fault_count_and_the_failing_flag():
    ata = {"smart_status": {"passed": True}, "ata_smart_attributes": {"table": [
        {"id": 5, "raw": {"value": 2}}, {"id": 9, "raw": {"value": 999}}, {"id": 197, "raw": {"value": 1}}]}}
    assert faults.smart_of(ata) == {"errors": 3, "failing": False}
    nvme = {"smart_status": {"passed": True}, "nvme_smart_health_information_log": {"media_errors": 4,
                                                                                    "critical_warning": 1}}
    assert faults.smart_of(nvme) == {"errors": 4, "failing": True}
    assert faults.smart_of({"smart_status": {"passed": False}}) == {"errors": None, "failing": True}
    assert faults.smart_of({}) == UNKNOWN


def test_smartctl_runs_only_when_installed_and_the_node_is_readable(tmp_path, monkeypatch):
    calls = []

    async def quick(command, timeout):
        calls.append(command)
        return answers.pop(0)

    monkeypatch.setattr(faults, "run_quick", quick)
    node = tmp_path / "sda"
    monkeypatch.setattr(faults.shutil, "which", lambda name: None)
    assert asyncio.run(faults.linux_smart("sda", tmp_path)) == UNKNOWN
    monkeypatch.setattr(faults.shutil, "which", lambda name: "/usr/sbin/smartctl")
    assert asyncio.run(faults.linux_smart("sda", tmp_path)) == UNKNOWN            # no device node
    node.write_text("")
    answers = [(0, json.dumps({"smart_status": {"passed": True}})), (faults.SMART_OPEN_FAILED, ""), (0, "{broken"),
               (None, "")]
    assert asyncio.run(faults.linux_smart("sda", tmp_path)) == {"errors": None, "failing": False}
    assert [asyncio.run(faults.linux_smart("sda", tmp_path)) for _ in range(3)] == [UNKNOWN] * 3
    assert calls[0][:4] == ["smartctl", "-j", "-H", "-A"] and calls[0][-1] == str(node)


def test_the_status_words_of_macos_and_windows():
    assert faults.mac_status("   SMART Status:   Verified") is False
    assert faults.mac_status("SMART Status: Failing") is True
    assert faults.mac_status("SMART Status: Not Supported") is None and faults.mac_status("") is None
    rows = json.dumps([{"HealthStatus": "Healthy"}, {"HealthStatus": "Warning"}, {"HealthStatus": "Odd"}])
    assert faults.windows_status(rows) == {"disk0": {"errors": None, "failing": False},
                                           "disk1": {"errors": None, "failing": True},
                                           "disk2": {"errors": None, "failing": None}}
    assert faults.windows_status(json.dumps({"HealthStatus": "Unhealthy"})) == {"disk0": {"errors": None,
                                                                                         "failing": True}}
    assert faults.windows_status("not json") == {} and faults.windows_status("42") == {}


def test_macos_and_windows_disks_through_their_commands(monkeypatch):
    async def quick(command, timeout):
        if command[:2] == ["diskutil", "list"]:
            return 0, "/dev/disk0 (internal, physical):\n/dev/disk2 (external, physical):\n"
        if command[:2] == ["diskutil", "info"]:
            return 0, "SMART Status: Verified" if command[2] == "disk0" else "SMART Status: Failing"
        return 0, json.dumps([{"HealthStatus": "Healthy"}])

    monkeypatch.setattr(faults, "run_quick", quick)
    assert asyncio.run(faults.mac_disks()) == {"disk0": {"errors": None, "failing": False},
                                               "disk2": {"errors": None, "failing": True}}
    assert asyncio.run(faults.windows_disks()) == {"disk0": {"errors": None, "failing": False}}


def test_read_picks_the_sources_of_the_running_system(monkeypatch):
    async def quick(command, timeout):
        return 1, ""

    monkeypatch.setattr(faults, "run_quick", quick)
    monkeypatch.setattr(faults, "linux_disks", lambda: ["sda"])
    monkeypatch.setattr(faults, "linux_memory", lambda: {"errors": 0, "uncorrected": 0})
    monkeypatch.setattr(faults.shutil, "which", lambda name: None)
    for platform, expected in (("linux", {"memory": {"errors": 0, "uncorrected": 0}, "disks": {"sda": UNKNOWN}}),
                               ("darwin", {"memory": {"errors": None, "uncorrected": None}, "disks": {}}),
                               ("win32", {"memory": {"errors": None, "uncorrected": None}, "disks": {}}),
                               ("freebsd", {"memory": {"errors": None, "uncorrected": None}, "disks": {}})):
        monkeypatch.setattr(faults.sys, "platform", platform)
        assert asyncio.run(faults.read()) == expected, platform
