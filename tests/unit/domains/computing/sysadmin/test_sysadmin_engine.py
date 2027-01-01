"""
engine/domains/computing/sysadmin: the parsers of every OS on recorded outputs (tests/support/samples/sysadmin_samples.py), the collection with the
commands mocked (nothing runs on this machine), the redaction of secrets, the closed list of fixes (argv templates,
validation, preview, undo, re-check) and the administrator elevation per OS.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest

from engine.domains.computing.sysadmin import (boot, commands, configs, disks, elevation, fixes, hardware, logs, network, overview,
                             packages, redact, services)
from engine.domains.computing.sysadmin.commands import CommandResult
from engine.domains.computing.sysadmin.report import Report
from tests.support.samples import sysadmin_samples as S


class FakeRunner:
    """commands.run / commands.which replaced: answers from a table (first key contained in the command line)."""

    def __init__(self, table, programs=None):
        self.table = list(table)
        self.programs = programs
        self.calls: list[str] = []

    def which(self, name):
        return f"/usr/bin/{name}" if self.programs is None or name in self.programs else None

    def run(self, argv, timeout=20.0, input=None, shown=""):
        argv = [str(part) for part in argv]
        line = " ".join(argv)
        self.calls.append(line)
        if self.programs is not None and argv[0] not in self.programs:
            return CommandResult(argv, None, missing=True, shown=shown)
        for key, out, code in self.table:
            if key in line:
                return CommandResult(argv, code, out, "" if code == 0 else out, shown=shown)
        return CommandResult(argv, None, missing=True, shown=shown)


@pytest.fixture()
def fake(monkeypatch):
    runner = FakeRunner([])
    monkeypatch.setattr(commands, "run", runner.run)
    monkeypatch.setattr(commands, "which", runner.which)
    return runner


# --------------------------------------------------------------------------- #
# Runner and report
# --------------------------------------------------------------------------- #

def test_real_runner_missing_program_and_c_locale():
    result = commands.run(["carlegid-no-such-program-xyz", "--help"])
    assert result.missing and not result.ok and "not available" in result.problem()
    env = commands.environment()
    assert env["LC_ALL"] == "C" and env["SYSTEMD_PAGER"] == "" and env["HOMEBREW_NO_AUTO_UPDATE"] == "1"
    assert commands.ps_quote("it's") == "'it''s'"


def test_report_render_sections_and_rights_hint():
    report = Report("sys_x", "linux")
    assert report.command(CommandResult(["df"], 1, "", "df: Permission denied"), "usage") is False
    report.fact("a fact")
    report.flag("a flag")
    text = report.render()
    assert "[sys_x on Linux]" in text and "Suspicious (1):" in text and "Sources: `df`" in text
    assert "administrator rights needed" in text


# --------------------------------------------------------------------------- #
# Redaction
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, secret", [
    ("psk=SuperSecretWifi", "SuperSecretWifi"), ("password: hunter2", "hunter2"),
    ("https://bob:s3cr3t@example.org/x", "s3cr3t"), ("Authorization: Bearer abc.def.ghi", "abc.def.ghi"),
    ("Cookie: session=1234567890abcdef", "1234567890abcdef"), ("Environment=API_TOKEN=s3cr3tvalue123", "s3cr3tvalue123"),
    ("contact alice.smith@example.org now", "alice.smith@example.org"), ("wep-key0=abcdef0123", "abcdef0123"),
    ("Server=db;Uid=sa;Pwd=Sup3rS3cret!;", "Sup3rS3cret"), ("ghp_abcdefghijklmnopqrstuvwxyz0123456789", "ghp_"),
])
def test_secrets_are_masked(text, secret):
    masked, count = redact.redact(text)
    assert secret not in masked and count >= 1


@pytest.mark.parametrize("text", ["PasswordAuthentication yes", "ask_password=false", "PWD=/home/user/project",
                                  "user@1000.service: Failed", "pam_unix(cron:session): session opened"])
def test_settings_and_units_are_kept(text):
    assert redact.redact(text) == (text, 0)


# --------------------------------------------------------------------------- #
# Overview
# --------------------------------------------------------------------------- #

def test_top_linux_reads_the_second_frame_only():
    rows = overview.parse_top_linux(S.TOP_LINUX)
    assert [row["pid"] for row in rows] == [2413765, 376363, 2765950]
    assert rows[0]["cpu"] == 1185 and rows[0]["rss"] == int(18.0 * 1024 ** 3) and rows[2]["command"] == "unattended-upgr"


def test_overview_linux_collected_and_flagged(fake, monkeypatch):
    files = {"/etc/os-release": S.OS_RELEASE, "/proc/meminfo": S.MEMINFO, "/proc/uptime": "93784.12 1000.0",
             "/proc/cpuinfo": "model name\t: Test CPU 9000\n"}
    monkeypatch.setattr(overview, "_read", lambda path: files.get(path, ""))
    monkeypatch.setattr(overview, "_psutil_rows", lambda: None)
    monkeypatch.setattr(os, "getloadavg", lambda: (40.0, 30.0, 20.0))
    monkeypatch.setattr(os, "cpu_count", lambda: 20)
    fake.programs = {"top"}
    fake.table = [("top -b", S.TOP_LINUX, 0)]
    report = overview.collect("linux")
    text = report.render()
    assert "system: Ubuntu 24.04.4 LTS" in text and "uptime: 1 d 2 h" in text and "Test CPU 9000, 20 logical" in text
    assert "python (pid 2413765) uses 1185% CPU" in text and "CPU overloaded: load 40.0 for 20" in text
    assert report.data["memory"]["used_share"] < 0.6 and "swap: 9.3 GB used of 32.0 GB" in text
    assert "programs used: top" in text and "`top -b -n 2 -d 0.5 -w 512`" in text
    assert "GPU" not in text                                         # nvidia-smi / lspci missing: nothing invented


def test_overview_windows_and_macos(fake, monkeypatch):
    fake.table = [("Win32_OperatingSystem", S.WIN_OVERVIEW, 0)]
    report = overview.collect("windows")
    text = report.render()
    assert "Microsoft Windows 11 Pro 10.0.22631 (build 22631)" in text and "uptime: 1 d 2 h" in text
    assert "CPU saturated: 97% busy" in text and "memory almost full: 94% in use" in text
    assert "MsMpEng (pid 888) uses 120% CPU" in text and "Intel(R) Iris(R) Xe Graphics" in text
    assert "PowerShell" in text
    rows = overview.parse_top_macos(S.TOP_MACOS)
    assert rows == [{"pid": 812, "command": "Google Chrome H", "cpu": 92.5, "rss": 1024 ** 3, "user": "alice",
                     "mem": 0.0}, {"pid": 95, "command": "WindowServer", "cpu": 12.0, "rss": 300 * 1024 ** 2,
                                   "user": "_windowserver", "mem": 0.0}]
    assert overview.parse_swapusage(S.SWAPUSAGE) == (2048 * 1024 ** 2, 1536 * 1024 ** 2)
    assert overview.parse_boottime(S.BOOTTIME) == 1700000000.0


# --------------------------------------------------------------------------- #
# Services
# --------------------------------------------------------------------------- #

def test_systemd_failed_units_json_and_plain(fake):
    assert services.parse_list_units(S.SYSTEMCTL_FAILED_JSON)[0]["unit"] == "nginx.service"
    assert services.parse_list_units(S.SYSTEMCTL_FAILED_PLAIN)[0]["active"] == "failed"
    fake.table = [("--user list-units", "[]", 0), ("list-units --failed", S.SYSTEMCTL_FAILED_JSON, 0)]
    text = services.collect("linux").render()
    assert "nginx.service [system] failed" in text and "no failed user units" in text


def test_one_failed_unit_with_its_log(fake):
    fake.table = [("systemctl show nginx", S.SYSTEMCTL_SHOW_FAILED, 0), ("journalctl", S.JOURNAL_JSON, 0)]
    report = services.collect("linux", "nginx")
    text = report.render()
    assert "nginx.service FAILED (result exit-code, exit status 1)" in text
    assert "Address already in use" in text and "hunter2" not in text and "abcd1234efgh" not in text
    assert services.state_of(report, "linux") == "failed" and services.boot_state_of(report, "linux") == "enabled"


def test_missing_unit_and_invalid_names(fake):
    fake.table = [("show nope", S.SYSTEMCTL_SHOW_MISSING, 0),
                  ("list-unit-files", '[{"unit_file":"nope-helper.service","state":"enabled"}]', 0)]
    text = services.collect("linux", "nope").render()
    assert "no service called nope" in text and "nope-helper.service" in text
    for bad in ("nginx; rm -rf /", "$(reboot)", "a b"):
        assert "not a valid service name" in services.collect("linux", bad).render()
    assert all("rm -rf" not in call for call in fake.calls)


def test_windows_and_macos_services(fake):
    fake.table = [("Where-Object { $_.Name -eq 'Spooler'", S.WIN_SERVICE_ONE, 0),
                  ("StartMode -eq 'Auto'", S.WIN_SERVICES_FAILED, 0)]
    text = services.collect("windows").render()
    assert "Spooler (Print Spooler) is automatic but Stopped, exit code 1067" in text and "gupdate" in text
    assert "Suspicious (1)" in text                                   # gupdate: stopped without an error
    one = services.collect("windows", "Spooler")
    assert services.state_of(one, "windows") == "inactive" and "terminated unexpectedly" in one.render()
    rows = services.parse_launchctl_list(S.LAUNCHCTL_LIST)
    assert rows[2] == {"pid": None, "status": 78, "label": "homebrew.mxcl.postgresql@16"}
    fake.table = [("launchctl list", S.LAUNCHCTL_LIST, 0)]
    text = services.collect("macos").render()
    assert "homebrew.mxcl.postgresql@16 not running, last exit status 78" in text and "1 Apple jobs" in text
    values = services.parse_launchctl_print(S.LAUNCHCTL_PRINT)
    assert values["state"] == "not running" and values["last exit code"] == "78: EX_CONFIG"


# --------------------------------------------------------------------------- #
# Logs
# --------------------------------------------------------------------------- #

def test_journal_summary_counts_distinct_flags_and_redaction():
    entries = logs.parse_journal_json(S.JOURNAL_JSON)
    assert len(entries) == 5 and entries[4].message == "hi"           # byte-array message decoded
    report = Report("sys_logs", "linux")
    logs.summarise(report, entries, 4)
    text = report.render()
    assert "4 entries: 3 err, 1 warning" in text and "[err] ×2 nginx.service" in text
    assert "out-of-memory kills: 1 entries" in text
    assert "hunter2" not in text and "abcd1234efgh" not in text and report.data["entries"] == 4


def test_syslog_windows_and_macos_logs():
    entries = logs.parse_syslog(S.SYSLOG)
    assert [e.source for e in entries] == ["CRON", "kernel", "NetworkManager"]
    assert entries[1].priority == 3 and entries[2].priority == 4 and entries[2].time > 0
    report = Report("sys_logs", "linux")
    logs.summarise(report, entries, 4)
    assert "file-system errors" in report.render()
    win = logs.parse_winevent_json(S.WIN_EVENTS)
    assert [e.priority for e in win] == [3, 4, 2] and "disk (System, event 7)" == win[0].source
    mac = logs.parse_log_ndjson(S.LOG_NDJSON)
    assert [e.priority for e in mac] == [3, 2] and mac[0].source == "mDNSResponder"


def test_log_commands_and_filters(fake):
    argv = logs.journal_argv(1000.0, 3, unit="nginx.service")
    assert argv[:4] == ["journalctl", "-o", "json", "--no-pager"] and "@1000" in argv and argv[-1] == "nginx.service"
    script = logs.windows_script(2, 4, "O'Brien")
    assert "Level=@(1,2,3)" in script and "ProviderName='O''Brien'" in script
    assert logs.macos_predicate(3, "sshd") == '(messageType == fault OR messageType == error) AND process == "sshd"'
    assert "not a valid unit" in logs.collect("linux", unit="a;b").render() and fake.calls == []
    assert logs.clamp_hours("9999") == logs.MAX_HOURS and logs.priority_level("error") == 3


# --------------------------------------------------------------------------- #
# Disks
# --------------------------------------------------------------------------- #

def test_df_inodes_smart_and_kernels():
    rows = disks.parse_df(S.DF_T, True)
    assert rows[3]["mount"] == "/media/user/My Disk" and rows[1]["free"] == 18271948 * 1024
    assert disks.parse_df_inodes(S.DF_I)["/"] == (3500572, 61030400)
    smart = disks.parse_smartctl(S.SMARTCTL_JSON)
    assert smart["passed"] and smart["problems"] == ["reallocated sectors: 12"] and smart["hours"] == 21000
    assert disks.parse_smartctl(S.SMARTCTL_NVME_JSON)["wear"] == 3
    assert disks.parse_smartctl(S.SMARTCTL_NO_RIGHTS)["passed"] is None
    assert disks.parse_kernel_list(S.DPKG_KERNELS, "6.8.0-139-generic") == ["linux-image-5.15.0-25-generic"]
    assert disks.parse_journal_usage(S.JOURNAL_USAGE) == int(1.8 * 1024 ** 3)


def test_folder_scan_sizes_files_and_budget(tmp_path):
    (tmp_path / "big").mkdir()
    (tmp_path / "big" / "f.bin").write_bytes(b"x" * 200_000)
    (tmp_path / "small.txt").write_text("hi")
    (tmp_path / "link").symlink_to(tmp_path / "big")
    result = disks.scan_folder(tmp_path, 10, 100_000)
    names = [name for name, _ in result["children"]]
    assert names[0] == "big" and "link" not in names and result["complete"]
    assert result["files"][0][1].endswith("f.bin")
    assert disks.scan_folder(tmp_path, -1, 100)["complete"] is False


def test_disk_usage_smart_and_free_space_linux(fake, tmp_path, monkeypatch):
    (tmp_path / ".cache").mkdir()
    (tmp_path / ".cache" / "c.bin").write_bytes(b"x" * 50_000)
    monkeypatch.setattr(os, "uname", lambda: os.uname_result(("Linux", "h", "6.8.0-139-generic", "", "x86_64")))
    fake.table = [("df -P -T", S.DF_T, 0), ("df -P -i", S.DF_I, 0), ("--scan", S.SMART_SCAN, 0),
                  ("smartctl -j -H -A -i /dev/sda", S.SMARTCTL_JSON, 0),
                  ("smartctl -j -H -A -i /dev/nvme0", S.SMARTCTL_NVME_JSON, 0),
                  ("--disk-usage", S.JOURNAL_USAGE, 0), ("journalctl -o json", "", 0),
                  ("dpkg-query", S.DPKG_KERNELS, 0), ("snap list --all", "Name Version Rev\ncore 1 17284 x y disabled\n", 0)]
    report = disks.collect("linux", "free_space", str(tmp_path), 5, home=tmp_path)
    text = report.render()
    assert "/ almost full: 93% used" in text and "/boot/efi" in text and "tmpfs" not in text
    assert "SMART /dev/sda: reallocated sectors: 12" in text and "SMART /dev/nvme0 Samsung SSD 980: PASSED" in text
    assert "candidate: system journal: 1.8 GB — sys_fix vacuum_journal" in text
    assert "1 old kernels installed (linux-image-5.15.0-25-generic)" in text and "disabled snap revisions" in text
    assert "USER files" in text and "never a sys_fix action" in text
    assert disks.free_bytes(report, "/") == 18271948 * 1024


def test_smart_missing_and_windows_disks(fake):
    fake.programs = {"df"}
    fake.table = [("df -P -k", S.DF_T.replace("Type     ", "").replace("ext4       ", "").replace(
        "tmpfs          ", "tmpfs ").replace("vfat           ", "").replace("exfat      ", ""), 0)]
    report = disks.collect("macos")
    assert any("smartctl" in line for line in report.unchecked)
    fake.programs = None
    fake.table = [("Get-Volume", S.WIN_DISKS, 0)]
    text = disks.collect("windows").render()
    assert "C:\\ (OS, NTFS): 5.0 GB free" in text and "almost full" in text
    assert "disk NVMe SAMSUNG: health Warning" in text and "disk / NTFS warnings or errors" in text


# --------------------------------------------------------------------------- #
# Network
# --------------------------------------------------------------------------- #

def test_network_parsers_all_oses():
    assert [i["name"] for i in network.parse_ip_addr(S.IP_ADDR_JSON)] == ["lo", "wlo1", "enp4s0"]
    assert network.parse_ip_route(S.IP_ROUTE_JSON)[0]["gateway"] == "192.168.1.254"
    assert network.parse_resolvectl(S.RESOLVECTL) == ["192.168.1.254", "2a00:23c8::1"]
    assert network.parse_resolv_conf(S.RESOLV_CONF) == ["127.0.0.53"]
    assert network.parse_ping(S.PING_OK) == {"loss": 0.0, "avg_ms": 1.996}
    assert network.parse_ping(S.PING_LOST)["loss"] == 100.0 and network.parse_ping(S.PING_WINDOWS)["avg_ms"] == 3.0
    ports = network.parse_ss(S.SS)
    assert ports[1] == {"proto": "tcp", "address": "0.0.0.0", "port": "22", "process": "sshd (pid 1201)"}
    assert ports[2]["address"] == "::" and "cupsd (pid 990), cupsd (pid 991)" == ports[3]["process"]
    assert network.parse_nmcli_wifi(S.NMCLI_WIFI) == {"ssid": "HomeNet:5G", "signal": 28, "security": "WPA2"}
    assert network.parse_netsh_wlan(S.NETSH_WLAN)["signal"] == 31
    mac = network.parse_ifconfig(S.IFCONFIG)
    assert mac[1] == {"name": "en0", "state": "active", "addresses": ["192.168.1.30"], "loopback": False}
    assert network.parse_netstat_default(S.NETSTAT_RN)[0]["gateway"] == "192.168.1.1"
    assert network.parse_scutil_dns(S.SCUTIL_DNS) == ["192.168.1.1", "1.1.1.1"]
    assert network.parse_lsof_listen(S.LSOF_LISTEN)[1]["process"] == "postgres (pid 700)"
    assert network.valid_host("example.com") and network.valid_host("::1") and not network.valid_host("a;b")


def test_dns_failure_while_the_gateway_answers(fake, monkeypatch):
    fake.table = [("ip -j addr", S.IP_ADDR_JSON, 0), ("ip -j route", S.IP_ROUTE_JSON, 0),
                  ("resolvectl", S.RESOLVECTL, 0), ("device wifi", S.NMCLI_WIFI, 0), ("nmcli -t -f DEVICE",
                                                                                     S.NMCLI_DEVICES, 0),
                  ("ss -H", S.SS, 0), ("ping", S.PING_OK, 0)]
    looked = []
    monkeypatch.setattr(network, "lookup", lambda name, timeout=5: (looked.append(name), ([], "timed out"))[1])
    report = network.collect("linux")
    text = report.render()
    assert looked == ["example.com"]
    assert "name lookup of example.com fails while the gateway answers: a DNS problem" in text
    assert "weak Wi-Fi signal (28%)" in text and "listening on ALL interfaces (2)" in text
    assert "ping -c 2 -W 2 192.168.1.254" in fake.calls


def test_target_port_and_windows_network(fake, monkeypatch):
    monkeypatch.setattr(network, "lookup", lambda name, timeout=5: (["10.0.0.9"], ""))
    monkeypatch.setattr(network, "connect", lambda host, port, timeout=5: "Connection refused")
    fake.table = [("Get-NetIPConfiguration", S.WIN_NETWORK, 0), ("netsh", S.NETSH_WLAN, 0),
                  ("ping -n 2", S.PING_WINDOWS, 0)]
    text = network.collect("windows", "nas.local", 445).render()
    assert "gateway 192.168.1.1: 0% loss, 3 ms average" in text and "cannot open TCP nas.local:445" in text
    assert "System (pid 4)" in text and "weak Wi-Fi signal (31%)" in text
    assert "not a host name" in network.collect("windows", "a;rm -rf").render()


# --------------------------------------------------------------------------- #
# Packages
# --------------------------------------------------------------------------- #

def test_package_parsers():
    assert packages.parse_apt_upgradable(S.APT_UPGRADABLE)[0] == {"name": "alsa-ucm-conf", "new": "1.2.10-1ubuntu5.15",
                                                                  "old": "1.2.10-1ubuntu5.14"}
    broken = packages.parse_dpkg_status(S.DPKG_STATUS)
    assert [row["name"] for row in broken] == ["linux-generic-hwe-24.04", "linux-image-7.0.0-34-generic", "broken-pkg"]
    assert packages.parse_apt_policy(S.APT_POLICY) == {"installed": "8.5.0-2ubuntu10.14",
                                                       "candidate": "8.5.0-2ubuntu10.15"}
    assert packages.parse_proc_locks(S.PROC_LOCKS) == {43516563: 4242, 37771686: 2192369}
    assert [r["name"] for r in packages.parse_dnf_check_update(S.DNF_CHECK_UPDATE)] == ["kernel", "openssl-libs"]
    assert packages.parse_pacman_qu(S.PACMAN_QU)[1]["new"] == "129.0.1-1"
    assert packages.parse_zypper_updates(S.ZYPPER_UPDATES) == [{"name": "vim", "old": "9.1.0-1.1", "new": "9.1.0-2.1"}]
    assert packages.parse_brew_outdated(S.BREW_OUTDATED)[0]["new"] == "2.46.0"
    assert packages.parse_winget_list(S.WINGET_LIST)[0] == {"name": "Git", "id": "Git.Git", "version": "2.45.1",
                                                           "available": "2.46.0", "source": "winget"}
    assert packages.valid_package("python3-venv") and not packages.valid_package("x; reboot")


def test_locks_apt_held_and_pacman_stale(tmp_path, monkeypatch):
    lock = tmp_path / "lock-frontend"
    lock.write_text("")
    monkeypatch.setattr(packages, "APT_LOCKS", (str(lock),))
    held = packages.lock_state("apt", f"1: POSIX  ADVISORY  WRITE {os.getpid()} 103:05:{lock.stat().st_ino} 0 EOF\n")
    assert held["locked"] and f"(pid {os.getpid()})" in held["holder"] and not held["stale"]
    assert not packages.lock_state("apt", "")["locked"]               # kernel locks: never stale
    pacman = tmp_path / "db.lck"
    pacman.write_text("")
    monkeypatch.setattr(packages, "PACMAN_LOCK", str(pacman))
    monkeypatch.setattr(packages, "_running", lambda names: [])
    assert packages.lock_state("pacman")["stale"]
    monkeypatch.setattr(packages, "_running", lambda names: [(77, "pacman")])
    assert packages.lock_state("pacman")["holder"] == "pacman (pid 77)"


def test_package_status_linux_and_version(fake, monkeypatch):
    fake.programs = {"apt-get", "apt", "dpkg-query", "apt-mark", "apt-cache", "snap"}
    fake.table = [("apt list --upgradable", S.APT_UPGRADABLE, 0), ("dpkg-query -W -f=${db:Status-Abbrev}\t${Package}",
                                                                    S.DPKG_STATUS, 0),
                  ("apt-mark showhold", "libglib2.0-0\n", 0), ("dpkg-query -W -f=${db:Status-Abbrev}\t${Version}",
                                                               "ii \t8.5.0-2ubuntu10.14\n", 0),
                  ("apt-cache policy", S.APT_POLICY, 0), ("snap list curl", "error: no matching snaps", 1)]
    monkeypatch.setattr(packages, "lock_state", lambda manager, proc=None: {"locked": False, "holder": "",
                                                                             "stale": False, "path": "/x"})
    text = packages.collect("linux").render()
    assert "apt: 2 pending updates" in text and "linux-image-7.0.0-34-generic 7.0.0-34.34 is half-configured" in text
    assert "held packages (never upgraded): libglib2.0-0" in text and "snap pending updates" in text
    report = packages.collect("linux", "curl")
    assert packages.installed_version(report) == "8.5.0-2ubuntu10.14" and "candidate version of curl" in report.render()
    assert "valid package name" in packages.collect("linux", "a b").render()


# --------------------------------------------------------------------------- #
# Hardware, boot
# --------------------------------------------------------------------------- #

def test_hardware_all_oses(fake):
    devices = hardware.parse_lspci_k(S.LSPCI_K)
    assert devices[0]["driver"] == "i915" and devices[1]["modules"] == ["iwlwifi"] and devices[1]["driver"] == ""
    fake.table = [("lspci", S.LSPCI_K, 0), ("lsusb", S.LSUSB, 0), ("lsmod", S.LSMOD, 0)]
    text = hardware.collect("linux", "nvidia").render()
    assert "Network controller Intel Corporation Alder Lake-P PCH CNVi WiFi" in text and "NO driver in use" in text
    assert "ISA bridge" not in text and "Logitech, Inc. Unifying Receiver" in text
    assert "module nvidia: LOADED, used by 523" in text
    fake.table = [("Win32_PnPEntity", S.WIN_PNP, 0)]
    report = hardware.collect("windows")
    assert report.flags == ["Realtek PCIe GbE Family Controller (Net): code 28, NO DRIVER installed"]
    fake.table = [("system_profiler", S.SYSTEM_PROFILER, 0)]
    text = hardware.collect("macos").render()
    assert "MacBook Air, chip Apple M2" in text and "Thunderbolt NIC has no driver" in text and "USB Keyboard" in text


def test_boot_all_oses(fake):
    assert boot.parse_analyze(S.ANALYZE) == {"firmware": 6.56, "loader": 8.505, "kernel": 2.844, "userspace": 14.367,
                                             "total": 32.278}
    assert boot.parse_blame(S.BLAME)[0] == ("apt-daily-upgrade.service", 61.407)
    assert boot.parse_blame(S.BLAME)[2] == ("foo.service", 0.512)
    fake.table = [("systemd-analyze blame", S.BLAME, 0), ("systemd-analyze", S.ANALYZE, 0),
                  ("--list-boots", S.LIST_BOOTS, 0), ("-b -1", S.JOURNAL_JSON, 0)]
    text = boot.collect("linux").render()
    assert "apt-daily-upgrade.service took 61.4 s" in text and "delays nothing visible" in text
    assert "previous boot: out-of-memory kills" in text and "last boots:" in text
    fake.table = [("Get-WinEvent", S.WIN_BOOT, 0)]
    text = boot.collect("windows").render()
    assert "event 6008 UNEXPECTED shutdown" in text and "took 48.2 s" in text
    fake.table = [("last reboot", "reboot    ~   Fri Oct 10 08:00\n", 0), ("log show", S.LOG_NDJSON, 0)]
    assert "previous shutdown cause -128: unknown (often memory)" in boot.collect("macos").render()


# --------------------------------------------------------------------------- #
# Configuration files
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name, kind", [("nginx.service", "systemd unit"), ("fstab", "fstab"),
                                        ("crontab", "crontab"), ("HomeNet.nmconnection", "NetworkManager profile"),
                                        ("sshd_config", "ssh config"), ("System.evtx", "Windows event log"),
                                        ("x.reg", "registry export"), ("Brewfile", "Brewfile"),
                                        ("com.x.plist", "plist"), ("system.journal", "journal file")])
def test_config_kinds(name, kind):
    assert configs.kind_of(Path("/etc") / name) == kind


def test_config_reading_and_redaction(tmp_path, monkeypatch):
    unit = tmp_path / "backup.service"
    unit.write_text(S.UNIT_FILE)
    report = configs.read("linux", unit)
    text = configs.render(report)
    assert "[Service] 4 settings: Environment, ExecStart, Type" in text.replace("Environment, Environment",
                                                                                 "Environment")
    assert "s3cr3tvalue123" not in text and "untrusted data" in text
    fstab = tmp_path / "fstab"
    fstab.write_text(S.FSTAB)
    monkeypatch.setattr(configs, "_uuid_exists", lambda spec: False if spec.startswith("UUID=") else None)
    text = configs.render(configs.read("linux", fstab))
    assert "is NOT on this computer and has no 'nofail'" in text and "hunter2" not in text
    profile = tmp_path / "HomeNet.nmconnection"
    profile.write_text(S.NMCONNECTION)
    assert "SuperSecretWifi" not in configs.render(configs.read("linux", profile))
    reg = tmp_path / "x.reg"
    reg.write_bytes(S.REG_EXPORT)
    text = configs.render(configs.read("windows", reg))
    assert "[HKEY_CURRENT_USER\\Software\\Demo] 2 values" in text and "hunter2" not in text
    export = tmp_path / "winget-export.json"
    export.write_text(S.WINGET_EXPORT)
    assert "2 packages: Git.Git, Mozilla.Firefox" in configs.render(configs.read("windows", export))
    brew = tmp_path / "Brewfile"
    brew.write_text(S.BREWFILE)
    assert "cask (1): firefox" in configs.render(configs.read("macos", brew))
    cron = tmp_path / "crontab"
    cron.write_text(S.CRONTAB)
    assert "*/5 * * * *: /usr/bin/backup.sh" in configs.render(configs.read("linux", cron))
    assert configs.parse_apt_sources(S.SOURCES_DEB822, True)[1].endswith("(disabled)")
    dmesg = tmp_path / "dmesg.txt"
    dmesg.write_text(S.DMESG)
    assert "disk I/O errors" in configs.render(configs.read("linux", dmesg))
    evtx = tmp_path / "System.evtx"
    evtx.write_bytes(b"ElfFile\x00")
    assert "python-evtx" in configs.render(configs.read("linux", evtx))


# --------------------------------------------------------------------------- #
# Fixes: closed list, validation, preview, undo, re-check
# --------------------------------------------------------------------------- #

def test_service_fix_templates_per_os(fake, monkeypatch):
    plan = fixes.plan("linux", "restart_service", {"name": "nginx"})
    assert plan.steps == [["systemctl", "restart", "nginx"]] and plan.admin
    assert fixes.plan("linux", "stop_service", {"name": "x", "scope": "user"}).steps == [["systemctl", "--user",
                                                                                         "stop", "x"]]
    assert fixes.plan("linux", "enable_service", {"name": "x"}).undo == "disable_service x"
    windows = fixes.plan("windows", "restart_service", {"name": "Spooler"})
    assert windows.steps[0][-1].endswith("Restart-Service -Name 'Spooler' -Force")
    mac = fixes.plan("macos", "restart_service", {"name": "homebrew.mxcl.nginx"})
    assert mac.steps == [["launchctl", "kickstart", "-k", "system/homebrew.mxcl.nginx"]]
    for bad in ("nginx; reboot", "$(id)", "", "a b"):
        with pytest.raises(fixes.FixError):
            fixes.plan("linux", "restart_service", {"name": bad})
    with pytest.raises(fixes.FixError, match="unknown action"):
        fixes.plan("linux", "run_anything", {"command": "rm -rf /"})


def test_service_fix_recheck(fake, monkeypatch):
    monkeypatch.setattr(fixes, "_wait_until", lambda check, seconds=6.0: check())
    fake.table = [("systemctl show nginx", S.SYSTEMCTL_SHOW_ACTIVE, 0), ("journalctl", "", 0)]
    passed, report = fixes.plan("linux", "restart_service", {"name": "nginx"}).recheck()
    assert passed and report.tool == "sys_services"
    fake.table = [("systemctl show nginx", S.SYSTEMCTL_SHOW_FAILED, 0), ("journalctl", "", 0)]
    assert fixes.plan("linux", "start_service", {"name": "nginx"}).recheck()[0] is False


def test_package_fix_templates_preview_and_undo(fake):
    fake.programs = {"apt-get", "dpkg-query", "apt-cache", "apt", "pacman", "winget", "brew", "journalctl"}
    fake.table = [("apt-get -s remove", "Remv curl [8.5.0]\nRemv libcurl4 [8.5.0]\n", 0),
                  ("apt-get -s install", "Inst htop (3.3.0 Ubuntu)\n", 0),
                  ("dpkg-query -W", "ii \t8.5.0\n", 0), ("apt-cache policy", S.APT_POLICY, 0)]
    remove = fixes.plan("linux", "remove_package", {"package": "curl"})
    assert remove.steps == [["apt-get", "remove", "-y", "curl"]] and remove.kind == "uninstall" and remove.admin
    assert remove.details == ["apt would REMOVE 2: curl, libcurl4"] and "install_package curl" in remove.undo
    install = fixes.plan("linux", "install_package", {"package": "htop"})
    assert install.steps == [["apt-get", "install", "-y", "htop"]] and "remove_package htop" in install.undo
    update = fixes.plan("linux", "update_package", {"package": "curl"})
    assert update.steps == [["apt-get", "install", "--only-upgrade", "-y", "curl"]]
    assert "apt-get install curl=8.5.0" in update.undo
    pacman = fixes.plan("linux", "update_package", {"package": "curl", "manager": "pacman"})
    assert pacman.steps == [["pacman", "-Syu", "--noconfirm"]] and "WHOLE system" in pacman.details[0]
    winget = fixes.plan("windows", "install_package", {"package": "Git.Git"})
    assert winget.steps[0][:5] == ["winget", "install", "--id", "Git.Git", "-e"] and not winget.admin
    assert fixes.plan("macos", "clean_package_cache", {}).steps == [["brew", "cleanup"]]
    with pytest.raises(fixes.FixError, match="not found here"):
        fixes.plan("linux", "install_package", {"package": "x", "manager": "dnf"})
    with pytest.raises(fixes.FixError, match="invalid package"):
        fixes.plan("linux", "install_package", {"package": "x && reboot"})
    with pytest.raises(fixes.FixError, match="revision"):
        fixes.plan("linux", "remove_package", {"package": "core", "revision": "17284"})


def test_maintenance_fixes(fake, monkeypatch):
    fake.programs = {"journalctl", "resolvectl", "nmcli", "apt-get", "pacman"}
    assert fixes.plan("linux", "vacuum_journal", {"size": "500M"}).steps == [["journalctl", "--vacuum-size=500M"]]
    with pytest.raises(fixes.FixError, match="at least 50M"):
        fixes.plan("linux", "vacuum_journal", {"size": "10M"})
    with pytest.raises(fixes.FixError, match="500M or 1G"):
        fixes.plan("linux", "vacuum_journal", {"size": "500M; rm"})
    monkeypatch.setattr(packages, "lock_state", lambda manager, proc=None: {"locked": True, "holder": "apt-get (pid 5)",
                                                                             "stale": False, "path": "/x"})
    with pytest.raises(fixes.FixError, match="never kill a running dpkg"):
        fixes.plan("linux", "release_lock", {})
    monkeypatch.setattr(packages, "lock_state", lambda manager, proc=None: {"locked": True, "holder": "",
                                                                             "stale": True, "path": "/var/lib/pacman/db.lck"})
    assert fixes.plan("linux", "release_lock", {"manager": "pacman"}).steps == [["rm", "-f", "/var/lib/pacman/db.lck"]]
    assert fixes.plan("linux", "flush_dns", {}).steps == [["resolvectl", "flush-caches"]]
    assert fixes.plan("windows", "flush_dns", {}).steps == [["ipconfig", "/flushdns"]]
    assert fixes.plan("macos", "flush_dns", {}).admin
    assert fixes.plan("linux", "renew_dhcp", {"interface": "wlo1"}).steps[1] == ["nmcli", "device", "connect", "wlo1"]
    assert fixes.plan("linux", "reload_connection", {"connection": "Home Net"}).steps == [
        ["nmcli", "connection", "up", "id", "Home Net"]]
    with pytest.raises(fixes.FixError):
        fixes.plan("linux", "reload_connection", {"connection": "x'; reboot"})
    with pytest.raises(fixes.FixError, match="Windows"):
        fixes.plan("linux", "repair_system", {})
    assert fixes.plan("windows", "repair_system", {}).steps[1] == ["sfc", "/scannow"]


def test_repair_system_recheck_reads_the_output():
    plan = fixes.plan("windows", "repair_system", {})
    plan.output = "Windows Resource Protection did not find any integrity violations."
    assert plan.recheck()[0]
    plan.output = "Windows Resource Protection found corrupt files but was unable to fix some of them."
    assert not plan.recheck()[0]


def test_end_process_guards(fake, monkeypatch):
    with pytest.raises(fixes.FixError, match="system itself"):
        fixes.plan("linux", "end_process", {"pid": 1})
    with pytest.raises(fixes.FixError, match="CarlEgid itself"):
        fixes.plan("linux", "end_process", {"pid": os.getpid()})
    monkeypatch.setattr(fixes, "carlegid_pids", lambda: set())
    monkeypatch.setattr(fixes, "_process_info", lambda os_name, pid: ("systemd-logind", False))
    with pytest.raises(fixes.FixError, match="core part"):
        fixes.plan("linux", "end_process", {"pid": 900})
    monkeypatch.setattr(fixes, "_process_info", lambda os_name, pid: ("firefox", False))
    plan = fixes.plan("linux", "end_process", {"pid": 900, "force": True})
    assert plan.steps == [["kill", "-KILL", "900"]] and plan.kind == "kill" and not plan.admin
    assert fixes.plan("windows", "end_process", {"pid": 900}).steps == [["taskkill", "/PID", "900"]]


def test_edit_config_diff_backup_free_name_and_recheck(tmp_path):
    target = tmp_path / "app.conf"
    target.write_text("[main]\nport = 80\nmode = fast\n")
    (tmp_path / "app.conf.carlegid-bak").write_text("an older backup")       # never overwritten
    plan = fixes.plan("linux", "edit_config", {"path": str(target), "find": "port = 80", "replace": "port = 8080"})
    assert plan.local is not None and not plan.steps and not plan.admin
    assert "-port = 80" in plan.details and "+port = 8080" in plan.details
    assert "app.conf.carlegid-bak.1" in plan.undo
    assert plan.local() == ""
    assert target.read_text() == "[main]\nport = 8080\nmode = fast\n"
    assert (tmp_path / "app.conf.carlegid-bak").read_text() == "an older backup"
    assert (tmp_path / "app.conf.carlegid-bak.1").read_text() == "[main]\nport = 80\nmode = fast\n"
    assert plan.recheck()[0]
    with pytest.raises(fixes.FixError, match="exactly once"):
        fixes.plan("linux", "edit_config", {"path": str(target), "find": "a", "replace": "b"})
    with pytest.raises(fixes.FixError, match="masked secret"):
        fixes.plan("linux", "edit_config", {"path": str(target), "find": "password=[masked]", "replace": "x"})


def test_edit_config_without_rights_is_staged_for_install(tmp_path, monkeypatch):
    target = tmp_path / "sshd_config"
    target.write_text("Port 22\n")
    monkeypatch.setattr(os, "access", lambda path, mode: False)
    plan = fixes.plan("linux", "edit_config", {"path": str(target), "find": "Port 22", "replace": "Port 2222"},
                      workspace=tmp_path)
    (step,) = plan.steps
    assert step[:5] == ["install", "-b", "-S", ".carlegid-bak", "-m"] and step[-1] == str(target) and plan.admin
    staged = Path(step[-2])
    assert staged.read_text() == "Port 2222\n" and target.read_text() == "Port 22\n"
    plan.cleanup()
    assert not staged.exists() and not staged.parent.exists()


# --------------------------------------------------------------------------- #
# Elevation
# --------------------------------------------------------------------------- #

def test_elevation_per_os(fake, monkeypatch):
    monkeypatch.setattr(elevation, "is_admin", lambda os_name: False)
    monkeypatch.setenv("DISPLAY", ":0")
    linux = elevation.wrap("linux", [["systemctl", "restart", "nginx"]], True)
    assert linux.steps == [["pkexec", "/usr/bin/systemctl", "restart", "nginx"]] and linux.method.startswith("pkexec")
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    manual = elevation.wrap("linux", [["dpkg", "--configure", "-a"], ["apt-get", "install", "-f", "-y"]], True)
    assert manual.steps == [] and manual.manual == "sudo dpkg --configure -a && sudo apt-get install -f -y"
    windows = elevation.wrap("windows", [["sfc", "/scannow"]], True)
    script = windows.steps[0][-1]
    assert "-Verb RunAs" in script and "Start-Process" in script
    encoded = script.split("'-EncodedCommand','")[1].split("'")[0]
    assert base64.b64decode(encoded).decode("utf-16-le") == ("$ErrorActionPreference='Stop'; & 'sfc' '/scannow'; "
                                                             "if ($LASTEXITCODE) { exit $LASTEXITCODE }")
    mac = elevation.wrap("macos", [["launchctl", "kickstart", "-k", 'system/a"b']], True)
    assert mac.steps[0][:2] == ["osascript", "-e"] and "with administrator privileges" in mac.steps[0][2]
    assert '\\"' in mac.steps[0][2]                                   # quotes escaped for AppleScript
    plain = elevation.wrap("linux", [["nmcli", "connection", "up", "id", "x"]], False)
    assert plain.steps == [["nmcli", "connection", "up", "id", "x"]] and "no administrator" in plain.method
    for steps in (linux.steps, windows.steps, mac.steps):
        assert not any("password" in part.lower() or part == "-S" for step in steps for part in step)
    assert elevation.refused(CommandResult(["pkexec", "x"], 126, "", "Error executing command as another user: "
                                           "Not authorized"))
    assert elevation.refused(CommandResult(["osascript"], 1, "", "execution error: User canceled. (-128)"))
    assert not elevation.refused(CommandResult(["pkexec", "x"], 1, "", "Job failed"))
