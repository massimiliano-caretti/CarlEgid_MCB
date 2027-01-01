"""
sys_fix re-checks and argument guards found wrong in the review of 2026-10-29: CRLF configuration files, non-UTF-8
files, autoremove and cache re-checks per package manager, update_package when already newest, macOS boot state,
names that look like options.
"""

from __future__ import annotations

import os

import pytest

from engine.domains.computing.sysadmin import commands, fixes, packages, rechecks, services
from engine.domains.computing.sysadmin.commands import CommandResult


class Runner:
    """commands.run answered from a table (first key contained in the command line)."""

    def __init__(self, table):
        self.table = list(table)
        self.calls: list[str] = []

    def run(self, argv, timeout=20.0, input=None, shown=""):
        argv = [str(part) for part in argv]
        line = " ".join(argv)
        self.calls.append(line)
        for key, out, code in self.table:
            if key in line:
                return CommandResult(argv, code, out, "" if code == 0 else out, shown=shown)
        return CommandResult(argv, None, missing=True, shown=shown)


@pytest.fixture()
def runner(monkeypatch):
    fake = Runner([])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", lambda name: f"/usr/bin/{name}")
    return fake


def test_edit_config_keeps_crlf_and_rechecks_it(tmp_path):
    target = tmp_path / "app.ini"
    target.write_bytes(b"[main]\r\nport = 80\r\n")
    plan = fixes.plan("linux", "edit_config", {"path": str(target), "find": "port = 80", "replace": "port = 8080"})
    assert plan.local() == ""
    assert target.read_bytes() == b"[main]\r\nport = 8080\r\n"
    assert plan.recheck()[0]


def test_edit_config_staged_copy_keeps_crlf(tmp_path, monkeypatch):
    target = tmp_path / "app.ini"
    target.write_bytes(b"a = 1\r\nb = 2\r\n")
    monkeypatch.setattr(os, "access", lambda path, mode: False)
    plan = fixes.plan("linux", "edit_config", {"path": str(target), "find": "b = 2", "replace": "b = 3"},
                      workspace=tmp_path)
    staged = next(path for path in tmp_path.glob("carlegid-sysfix-*/app.ini"))
    assert staged.read_bytes() == b"a = 1\r\nb = 3\r\n"
    plan.cleanup()


def test_edit_config_refuses_a_non_utf8_file(tmp_path):
    target = tmp_path / "latin.conf"
    target.write_bytes(b"name = caf\xe9\nport = 80\n")
    with pytest.raises(fixes.FixError, match="only UTF-8"):
        fixes.plan("linux", "edit_config", {"path": str(target), "find": "port = 80", "replace": "port = 81"})


@pytest.mark.parametrize("manager, ok, text, left", [
    ("apt", True, "Remv linux-image-6.1 [6.1]\nRemv libfoo [1]\n", 2),
    ("apt", False, "E: Could not get lock", None),
    ("dnf", True, "Dependencies resolved.\nNothing to do.\nComplete!\n", 0),
    ("dnf", False, "Transaction Summary\n=====\nRemove  3 Packages\n\nOperation aborted.\n", 3),
    ("dnf", False, "Error: something unexpected\n", None),
    ("yum", False, "Removing:\n foo x86_64\nRemove  1 Package\n", 1),
    ("brew", True, "==> Would autoremove 2 unneeded formulae:\nlibfoo\nlibbar\n", 2),
    ("brew", True, "", 0),
    ("brew", False, "Error: invalid option", None),
])
def test_autoremove_left_per_manager(manager, ok, text, left):
    assert rechecks.parse_autoremove(manager, ok, text) == left


def test_autoremove_recheck_runs_a_valid_command_per_manager(runner, monkeypatch):
    monkeypatch.setattr(packages, "managers", lambda os_name: ["brew"])
    monkeypatch.setattr(packages, "system_manager", lambda os_name: "brew")
    runner.table = [("brew autoremove --dry-run", "==> Would autoremove 1 unneeded formula:\nlibfoo\n", 0)]
    plan = fixes.plan("macos", "autoremove_packages", {})
    passed, report = plan.recheck()
    assert not passed and "brew autoremove --dry-run" in runner.calls
    runner.table = [("brew autoremove --dry-run", "", 0)]
    assert plan.recheck()[0]
    monkeypatch.setattr(packages, "managers", lambda os_name: ["dnf"])
    monkeypatch.setattr(packages, "system_manager", lambda os_name: "dnf")
    runner.table = [("dnf --assumeno autoremove", "Error: unexpected", 1)]
    assert not fixes.plan("linux", "autoremove_packages", {}).recheck()[0]      # unreadable: not FIXED


def test_cache_recheck_compares_before_and_after(monkeypatch):
    from engine.domains.computing.sysadmin import disks

    mb = 1024 ** 2
    monkeypatch.setattr(disks, "_folder_total", lambda path, seconds=5.0: 300 * mb)
    assert rechecks.cache_check("linux", "dnf", "/var/cache/dnf", ["dnf"], 900 * mb)[0]     # shrank: metadata stays
    assert not rechecks.cache_check("linux", "dnf", "/var/cache/dnf", ["dnf"], 300 * mb)[0]  # nothing freed
    monkeypatch.setattr(disks, "_folder_total", lambda path, seconds=5.0: 10 * mb)
    assert rechecks.cache_check("linux", "apt", "/var/cache/apt/archives", ["apt-get"], 10 * mb)[0]


def test_update_package_already_newest_is_refused(runner, monkeypatch):
    monkeypatch.setattr(packages, "managers", lambda os_name: ["apt"])
    monkeypatch.setattr(packages, "system_manager", lambda os_name: "apt")
    runner.table = [("dpkg-query", "ii \t8.5.0-2\n", 0),
                    ("apt-cache policy", "curl:\n  Installed: 8.5.0-2\n  Candidate: 8.5.0-2\n", 0)]
    with pytest.raises(fixes.FixError, match="already the newest"):
        fixes.plan("linux", "update_package", {"package": "curl"})
    runner.table[1] = ("apt-cache policy", "curl:\n  Installed: 8.5.0-2\n  Candidate: 8.6.0-1\n", 0)
    assert fixes.plan("linux", "update_package", {"package": "curl"}).target == "curl"


def test_macos_boot_state_reads_print_disabled(runner, monkeypatch):
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    disabled = 'disabled services = {\n\t"com.example.agent" => disabled\n\t"com.other" => enabled\n}\n'
    runner.table = [("launchctl print-disabled", disabled, 0), ("launchctl print", "\tstate = running\n", 0)]
    assert services.boot_state_of(services.collect("macos", "com.example.agent"), "macos") == "disabled"
    assert services.boot_state_of(services.collect("macos", "com.other"), "macos") == "enabled"
    assert services.boot_state_of(services.collect("macos", "com.unlisted"), "macos") == "enabled"
    assert services.parse_print_disabled('\t"com.old" => true\n') == {"com.old": "disabled"}


@pytest.mark.parametrize("action, args", [
    ("restart_service", {"name": "-H"}), ("renew_dhcp", {"interface": "-r"}),
    ("reload_connection", {"connection": "--help"}),
])
def test_names_starting_with_a_dash_are_refused(runner, action, args):
    with pytest.raises(fixes.FixError):
        fixes.plan("linux", action, args)
