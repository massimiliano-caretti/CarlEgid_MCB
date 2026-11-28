"""System maintenance fixes: journal, stale locks, DNS, DHCP, connections, processes, repairs."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from engine.domains.computing.sysadmin import commands, packages
from engine.domains.computing.sysadmin.report import Report

from engine.domains.computing.sysadmin import fixes      # names tests replace are read on the package at call time
from engine.domains.computing.sysadmin.fixes.common import (
    INTERFACE_PATTERN, CONNECTION_PATTERN, SIZE_PATTERN, MIN_JOURNAL_BYTES, PROTECTED_PROCESSES, LONG_TIMEOUT_S,
    FixError, Plan, _ps, _manager,
)


# --------------------------------------------------------------------------- #
# System maintenance
# --------------------------------------------------------------------------- #

def _vacuum_plan(os_name: str, args: dict) -> Plan:
    if os_name != "linux" or not commands.which("journalctl"):
        raise FixError("vacuum_journal is for Linux with systemd (journalctl)")
    size = str(args.get("size") or "").strip().upper()
    match = SIZE_PATTERN.match(size)
    if not match:
        raise FixError("size must look like 500M or 1G")
    target = int(match.group(1)) * {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[match.group(2).upper()]
    if target < MIN_JOURNAL_BYTES:
        raise FixError("keep at least 50M of journal: the recent logs are needed to diagnose problems")

    def check() -> tuple[bool, Report]:
        from engine.domains.computing.sysadmin.disks import parse_journal_usage

        report = Report("sys_disks", os_name)
        result = commands.run(["journalctl", "--disk-usage"], timeout=20)
        report.command(result, "journal size", "journalctl")
        used = parse_journal_usage(result.stdout)
        report.fact(f"journal now: {'?' if used is None else f'{used / 1024 ** 2:.0f} MB'} (target {size})")
        return used is not None and used <= target * 1.15, report

    return Plan("vacuum_journal", size, [["journalctl", f"--vacuum-size={size}"]], True,
                f"the oldest archived journal files are deleted until the journal takes at most {size}",
                "not reversible: the deleted log entries are gone (they are system logs, not user files)", "low",
                check)


def _lock_plan(os_name: str, args: dict) -> Plan:
    if os_name != "linux":
        raise FixError("release_lock is for Linux package managers")
    manager = _manager(os_name, args)
    state = packages.lock_state(manager)
    if manager == "apt":
        raise FixError("apt's locks are kernel locks, released automatically when their process ends: "
                       + (f"it is held by {state['holder']}: wait for it to finish (never kill a running dpkg)"
                          if state["locked"] else "apt is not locked. If apt still complains, an install was "
                          "interrupted: use repair_packages"))
    if not state["stale"]:
        raise FixError(f"{manager} is not stale-locked" + (f": {state['holder']} is using it, wait for it to finish"
                                                         if state["holder"] else ""))
    path = state["path"]

    def check() -> tuple[bool, Report]:
        report = Report("sys_packages", os_name)
        after = packages.lock_state(manager)
        report.source(path)
        report.fact(f"{manager} lock {path}: {'still there' if after['locked'] else 'gone'}")
        return not after["locked"], report

    return Plan("release_lock", path, [["rm", "-f", path]], True, f"the stale lock file {path} is removed (no "
                f"{manager} process is running)", "nothing to undo: the package manager recreates it when it runs",
                "low (checked: no process holds it)", check)


def _dns_plan(os_name: str, args: dict) -> Plan:
    from engine.domains.computing.sysadmin import network

    name = str(args.get("name") or network.DEFAULT_LOOKUP)
    if not network.valid_host(name):
        raise FixError("invalid host name to test after the flush")
    if os_name == "windows":
        steps, admin = [["ipconfig", "/flushdns"]], False
    elif os_name == "macos":
        steps, admin = [["dscacheutil", "-flushcache"], ["killall", "-HUP", "mDNSResponder"]], True
    elif commands.which("resolvectl"):
        steps, admin = [["resolvectl", "flush-caches"]], False
    elif commands.which("nscd"):
        steps, admin = [["nscd", "-i", "hosts"]], True
    else:
        raise FixError("no DNS cache service runs on this computer (systemd-resolved / nscd): nothing to flush")

    def check() -> tuple[bool, Report]:
        report = Report("sys_network", os_name)
        addresses, error = network.lookup(name)
        report.source(f"name lookup of {name}")
        report.fact(f"name lookup {name}: {', '.join(addresses[:3]) if addresses else 'FAILED ' + error}")
        return bool(addresses), report

    return Plan("flush_dns", "DNS cache", steps, admin, "the cached name lookups are forgotten (asked again to the "
                "DNS servers)", "nothing to undo", "none", check, timeout=60)


def _network_check(os_name: str) -> Callable[[], tuple[bool, Report]]:
    def check() -> tuple[bool, Report]:
        from engine.domains.computing.sysadmin import network

        report = network.collect(os_name)
        ping = report.data.get("gateway_ping") or {}
        return bool(report.data.get("gateway")) and (ping.get("loss") is not None and ping["loss"] < 100), report

    return lambda: fixes._wait_until(check, 15.0)


def _dhcp_plan(os_name: str, args: dict) -> Plan:
    interface = str(args.get("interface") or "").strip()
    if not INTERFACE_PATTERN.match(interface):
        raise FixError("give the network interface (e.g. wlan0, eth0, en0, \"Wi-Fi\")")
    if os_name == "windows":
        steps, admin = [["ipconfig", "/release", interface], ["ipconfig", "/renew", interface]], True
    elif os_name == "macos":
        steps, admin = [["ipconfig", "set", interface, "DHCP"]], True
    elif commands.which("nmcli"):
        steps, admin = [["nmcli", "device", "disconnect", interface], ["nmcli", "device", "connect", interface]], False
    elif commands.which("dhclient"):
        steps, admin = [["dhclient", "-r", interface], ["dhclient", interface]], True
    else:
        raise FixError("neither NetworkManager (nmcli) nor dhclient is available")
    return Plan("renew_dhcp", interface, steps, admin, f"{interface} drops its address and asks the router for one "
                "again", "nothing to undo (the router gives an address again)", "medium: the connection drops for "
                "a few seconds; a remote session over this interface is cut", _network_check(os_name), timeout=90)


def _reload_plan(os_name: str, args: dict) -> Plan:
    connection = str(args.get("connection") or args.get("interface") or "").strip()
    if not CONNECTION_PATTERN.match(connection):
        raise FixError("give the connection (NetworkManager profile, Windows adapter or macOS network service) name")
    if os_name == "windows":
        steps, admin = [_ps(f"Restart-NetAdapter -Name {commands.ps_quote(connection)} -Confirm:$false")], True
    elif os_name == "macos":
        steps = [["networksetup", "-setnetworkserviceenabled", connection, "off"],
                 ["networksetup", "-setnetworkserviceenabled", connection, "on"]]
        admin = True
    elif commands.which("nmcli"):
        steps, admin = [["nmcli", "connection", "up", "id", connection]], False
    else:
        raise FixError("NetworkManager (nmcli) is not available")
    return Plan("reload_connection", connection, steps, admin, f"the connection {connection} is re-activated",
                "nothing to undo", "medium: the connection drops for a few seconds", _network_check(os_name),
                timeout=90)


def _process_info(os_name: str, pid: int) -> tuple[str, bool]:
    """(process name, owned by another user)."""
    if os_name == "linux":
        try:
            name = Path(f"/proc/{pid}/comm").read_text().strip()
            uid = int(re.search(r"^Uid:\s+(\d+)", Path(f"/proc/{pid}/status").read_text(), re.M).group(1))
            return name, uid != os.getuid()
        except (OSError, AttributeError, ValueError):
            return "", False
    if os_name == "macos":
        result = commands.run(["ps", "-o", "user=,comm=", "-p", str(pid)], timeout=10)
        parts = result.stdout.split(None, 1)
        if len(parts) == 2:
            import getpass

            return Path(parts[1].strip()).name, parts[0] != getpass.getuser()
        return "", False
    result = commands.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], timeout=15)
    match = re.match(r'^"([^"]+)","(\d+)"', result.stdout.strip())
    return (match.group(1), False) if match else ("", False)


def carlegid_pids() -> set[int]:
    from engine.security.guards.destructive_eval import _carlegid_pids

    pids = set(_carlegid_pids())
    pids.add(os.getpid())
    if hasattr(os, "getppid"):
        pids.add(os.getppid())
    return pids


def _kill_plan(os_name: str, args: dict) -> Plan:
    from engine.core.platform.os_support import pid_alive

    try:
        pid = int(args.get("pid"))
    except (TypeError, ValueError):
        raise FixError("give the process id (pid) from sys_overview") from None
    if pid <= 1:
        raise FixError("pid 0 / 1 is the system itself")
    if pid in fixes.carlegid_pids():
        raise FixError("that process is CarlEgid itself or was started by it: stop CarlEgid's work from its "
                       "interface instead")
    name, foreign = fixes._process_info(os_name, pid)
    if not name:
        raise FixError(f"no process with pid {pid}")
    if name.lower() in {item.lower() for item in PROTECTED_PROCESSES}:
        raise FixError(f"{name} (pid {pid}) is a core part of the operating system: ending it would crash or log "
                       "out the computer")
    force = bool(args.get("force"))
    if os_name == "windows":
        steps = [["taskkill", "/PID", str(pid), *(["/F"] if force else [])]]
    else:
        steps = [["kill", "-KILL" if force else "-TERM", str(pid)]]

    def check() -> tuple[bool, Report]:
        report = Report("sys_overview", os_name)
        alive = pid_alive(pid) and fixes._process_info(os_name, pid)[0] == name
        report.source(f"process {pid} lookup")
        report.fact(f"{name} (pid {pid}): {'still running' if alive else 'ended'}")
        return not alive, report

    return Plan("end_process", f"{name} (pid {pid})", steps, foreign, f"{name} (pid {pid}) is "
                + ("killed at once (unsaved work in it is lost)" if force else "asked to close"),
                f"start {name} again", "medium: unsaved work in that program is lost",
                lambda: fixes._wait_until(check, 5.0), kind="kill", timeout=30)


def _repair_packages_plan(os_name: str, args: dict) -> Plan:
    if os_name != "linux" or "apt" not in packages.managers(os_name):
        raise FixError("repair_packages is for Debian / Ubuntu (dpkg / apt); on Windows use repair_system")
    state = packages.lock_state("apt")
    if state["locked"]:
        raise FixError(f"apt is in use by {state['holder']}: wait for it to finish, then repair")

    def check() -> tuple[bool, Report]:
        report = packages.collect(os_name)
        return not report.data.get("broken"), report

    return Plan("repair_packages", "dpkg / apt", [["dpkg", "--configure", "-a"], ["apt-get", "install", "-f", "-y"]],
                True, "the interrupted package installs are completed (configured) and missing dependencies "
                "installed", "nothing to undo: it completes what was already being installed",
                "low; if a package script fails again, its error is shown", check, timeout=LONG_TIMEOUT_S)


def _repair_system_plan(os_name: str, args: dict) -> Plan:
    if os_name != "windows":
        raise FixError("repair_system is for Windows (DISM / sfc); on Linux use repair_packages, on macOS Disk "
                       "Utility's First Aid")
    steps = [["DISM", "/Online", "/Cleanup-Image", "/RestoreHealth"], ["sfc", "/scannow"]]
    plan = Plan("repair_system", "Windows system files", steps, True, "Windows system files are compared with "
                "the originals and repaired (DISM downloads them from Windows Update)", "nothing to undo",
                "low; it takes 10-40 minutes", lambda: (False, Report("sys_fix", os_name)), timeout=LONG_TIMEOUT_S)

    def check() -> tuple[bool, Report]:
        report = Report("sys_fix", os_name)
        output = plan.output.lower()
        report.source("output of DISM / sfc")
        passed = "did not find any integrity violations" in output or "successfully repaired" in output
        report.fact("sfc: " + ("no integrity violation left" if passed else "the result does not say the files "
                               "are healthy (see %WINDIR%\\Logs\\CBS\\CBS.log)"))
        return passed, report

    plan.recheck = check
    return plan
