"""
sys_packages: the package managers found at run time, the installed / candidate version of a package, pending
updates, broken and held packages, and a locked package manager with WHO holds the lock.

  Linux    apt / dpkg, dnf / rpm, pacman, zypper (+ flatpak and snap listed); locks from /proc/locks (no root needed)
  Windows  winget
  macOS    Homebrew (brew), softwareupdate (named only: it contacts Apple)

Everything here reads the LOCAL package database and cache: pending updates are those already known to the cache
(refreshing the lists contacts the repositories, which only a confirmed sys_fix action does). Package names are
validated before they reach a command.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.report import Report

PACKAGE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._:@/\-]{0,200}$")
LINUX_MANAGERS = ("apt", "dnf", "pacman", "zypper", "flatpak", "snap", "brew")
APT_LOCKS = ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock", "/var/lib/apt/lists/lock",
             "/var/cache/apt/archives/lock")
PACMAN_LOCK = "/var/lib/pacman/db.lck"
ZYPPER_LOCK = "/run/zypp.pid"
UPDATES_SHOWN = 30


def valid_package(name: str) -> bool:
    return bool(PACKAGE_PATTERN.match(name or ""))


def managers(os_name: str) -> list[str]:
    """The package managers of this computer, the system one first."""
    if os_name == "windows":
        return ["winget"] if commands.which("winget") else []
    if os_name == "macos":
        return ["brew"] if commands.which("brew") else []
    found = []
    probes = {"apt": "apt-get", "dnf": "dnf", "pacman": "pacman", "zypper": "zypper", "flatpak": "flatpak",
              "snap": "snap", "brew": "brew"}
    for name in LINUX_MANAGERS:
        if commands.which(probes[name]):
            found.append(name)
    if "dnf" not in found and commands.which("yum"):
        found.insert(0, "yum")
    return found


def system_manager(os_name: str) -> str:
    for name in managers(os_name):
        if name in ("apt", "dnf", "yum", "pacman", "zypper", "winget", "brew"):
            return name
    return ""


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def parse_apt_upgradable(text: str) -> list[dict[str, str]]:
    rows = []
    for line in text.splitlines():
        match = re.match(r"^([^/\s]+)/\S+\s+(\S+)\s+\S+\s+\[upgradable from: ([^\]]+)\]", line)
        if match:
            rows.append({"name": match.group(1), "new": match.group(2), "old": match.group(3)})
    return rows


def parse_dpkg_status(text: str) -> list[dict[str, str]]:
    """`dpkg-query -W -f '${db:Status-Abbrev}\\t${Package}\\t${Version}\\n'`: the packages in a broken state."""
    broken = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        if not status or status in ("ii", "rc", "un", "pn", "hi"):
            continue
        if len(status) >= 2 and status[1] in "UFHWt" or (len(status) == 3 and status[2] == "R"):
            broken.append({"status": status, "name": parts[1], "version": parts[2] if len(parts) > 2 else ""})
    return broken


DPKG_STATES = {"U": "unpacked, not configured", "F": "half-configured (a configuration failed)",
               "H": "half-installed", "W": "waiting for a trigger", "t": "trigger pending"}


def parse_apt_policy(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key in ("Installed", "Candidate"):
            values[key.lower()] = value.strip()
    return values


def parse_proc_locks(text: str) -> dict[int, int]:
    """/proc/locks: inode -> pid holding a lock on it."""
    holders = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 6 and parts[4].isdigit():
            inode = parts[5].rsplit(":", 1)[-1]
            if inode.isdigit():
                holders[int(inode)] = int(parts[4])
    return holders


def parse_dnf_check_update(text: str) -> list[dict[str, str]]:
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and "." in parts[0] and not line.startswith((" ", "Last metadata", "Obsoleting")):
            rows.append({"name": parts[0].rsplit(".", 1)[0], "new": parts[1], "old": ""})
    return rows


def parse_pacman_qu(text: str) -> list[dict[str, str]]:
    rows = []
    for line in text.splitlines():
        match = re.match(r"^(\S+) (\S+) -> (\S+)", line)
        if match:
            rows.append({"name": match.group(1), "old": match.group(2), "new": match.group(3)})
    return rows


def parse_zypper_updates(text: str) -> list[dict[str, str]]:
    rows = []
    for line in text.splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) >= 6 and parts[0] == "v":
            rows.append({"name": parts[2], "old": parts[3], "new": parts[4]})
    return rows


def parse_brew_outdated(text: str) -> list[dict[str, str]]:
    data = json.loads(text or "{}")
    rows = []
    for item in (data.get("formulae") or []) + (data.get("casks") or []):
        rows.append({"name": item.get("name", "?"), "old": ", ".join(item.get("installed_versions") or [])
                     if isinstance(item.get("installed_versions"), list) else str(item.get("installed_versions", "")),
                     "new": item.get("current_version", "")})
    return rows


def parse_winget_list(text: str) -> list[dict[str, str]]:
    """`winget list` / `winget upgrade` table: Name, Id, Version, Available (column positions from the header)."""
    lines = text.splitlines()
    header_index = next((i for i, line in enumerate(lines) if re.match(r"^Name\s+Id\s+Version", line)), None)
    if header_index is None:
        return []
    header = lines[header_index]
    starts = {name: header.index(name) for name in ("Name", "Id", "Version", "Available", "Source") if name in header}
    order = sorted(starts.items(), key=lambda item: item[1])
    rows = []
    for line in lines[header_index + 2:]:
        if not line.strip() or re.match(r"^\d+ upgrades? available", line):
            continue
        row = {}
        for position, (name, start) in enumerate(order):
            end = order[position + 1][1] if position + 1 < len(order) else None
            row[name.lower()] = line[start:end].strip()
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- #
# Locks (Linux)
# --------------------------------------------------------------------------- #

def _process_name(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return "?"


def _running(names: tuple[str, ...]) -> list[tuple[int, str]]:
    found = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return found
    for entry in entries:
        if entry.isdigit():
            name = _process_name(int(entry))
            if name in names:
                found.append((int(entry), name))
    return found


def lock_state(manager: str, proc_locks: str | None = None) -> dict[str, Any]:
    """{"locked": bool, "holder": "name (pid N)", "stale": bool, "path": lock file} of a Linux package manager."""
    if manager == "apt":
        if proc_locks is None:
            try:
                proc_locks = Path("/proc/locks").read_text()
            except OSError:
                proc_locks = ""
        holders = parse_proc_locks(proc_locks)
        for path in APT_LOCKS:
            try:
                inode = os.stat(path).st_ino
            except OSError:
                continue
            if inode in holders:
                pid = holders[inode]
                return {"locked": True, "holder": f"{_process_name(pid)} (pid {pid})", "pid": pid, "stale": False,
                        "path": path}
        # apt locks are kernel locks: a dead process cannot leave one behind
        return {"locked": False, "holder": "", "stale": False, "path": APT_LOCKS[0]}
    if manager == "pacman":
        if not os.path.exists(PACMAN_LOCK):
            return {"locked": False, "holder": "", "stale": False, "path": PACMAN_LOCK}
        running = _running(("pacman", "pamac", "yay", "paru", "pacman-key"))
        if running:
            pid, name = running[0]
            return {"locked": True, "holder": f"{name} (pid {pid})", "pid": pid, "stale": False, "path": PACMAN_LOCK}
        return {"locked": True, "holder": "", "stale": True, "path": PACMAN_LOCK}
    if manager == "zypper":
        try:
            pid = int(Path(ZYPPER_LOCK).read_text().strip() or 0)
        except (OSError, ValueError):
            return {"locked": False, "holder": "", "stale": False, "path": ZYPPER_LOCK}
        if pid and os.path.exists(f"/proc/{pid}"):
            return {"locked": True, "holder": f"{_process_name(pid)} (pid {pid})", "pid": pid, "stale": False,
                    "path": ZYPPER_LOCK}
        return {"locked": bool(pid), "holder": "", "stale": bool(pid), "path": ZYPPER_LOCK}
    return {"locked": False, "holder": "", "stale": False, "path": ""}


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def _updates(report: Report, rows: list[dict[str, str]], manager: str) -> None:
    report.data.setdefault("updates", {})[manager] = rows
    if not rows:
        report.fact(f"{manager}: no pending updates known to the local cache")
        return
    report.fact(f"{manager}: {len(rows)} pending updates: " + ", ".join(
        f"{row['name']} {row.get('old') or '?'} → {row.get('new') or '?'}" for row in rows[:UPDATES_SHOWN])
        + (" ..." if len(rows) > UPDATES_SHOWN else ""))


def _version(report: Report, manager: str, package: str) -> None:
    found = ""
    if manager == "apt":
        result = commands.run(["dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${Version}\n", package], timeout=15)
        report.source(result.display)
        line = result.stdout.strip().splitlines()[0] if result.ok and result.stdout.strip() else ""
        if line.startswith("ii"):
            found = line.split("\t")[-1]
        policy = commands.run(["apt-cache", "policy", package], timeout=20)
        if report.command(policy, f"candidate version of {package}", "apt-cache"):
            values = parse_apt_policy(policy.stdout)
            if values.get("candidate") and values.get("candidate") != "(none)":
                report.fact(f"apt: candidate version of {package} in the cache: {values['candidate']}")
                report.data["candidate"] = values["candidate"]
    elif manager in ("dnf", "yum", "zypper"):
        result = commands.run(["rpm", "-q", "--qf", "%{VERSION}-%{RELEASE}\n", package], timeout=15)
        report.source(result.display)
        found = result.stdout.strip() if result.ok else ""
    elif manager == "pacman":
        result = commands.run(["pacman", "-Q", package], timeout=15)
        report.source(result.display)
        found = result.stdout.split()[-1] if result.ok and result.stdout.split() else ""
    elif manager == "flatpak":
        result = commands.run(["flatpak", "info", package], timeout=15)
        report.source(result.display)
        match = re.search(r"^\s*Version: (\S+)", result.stdout, re.M) if result.ok else None
        found = match.group(1) if match else ("installed" if result.ok else "")
    elif manager == "snap":
        result = commands.run(["snap", "list", package], timeout=15)
        report.source(result.display)
        lines = result.stdout.splitlines() if result.ok else []
        found = lines[1].split()[1] if len(lines) > 1 and len(lines[1].split()) > 1 else ""
    elif manager == "brew":
        result = commands.run(["brew", "list", "--versions", package], timeout=30)
        report.source(result.display)
        found = " ".join(result.stdout.split()[1:]) if result.ok else ""
    elif manager == "winget":
        result = commands.run(["winget", "list", "--id", package, "-e", "--disable-interactivity",
                               "--accept-source-agreements"], timeout=60)
        report.source(result.display)
        rows = parse_winget_list(result.stdout) if result.ok else []
        if rows:
            found = rows[0].get("version", "")
            if rows[0].get("available"):
                report.fact(f"winget: {package} {rows[0]['available']} available")
    report.used(manager)
    report.data.setdefault("versions", {})[manager] = found
    if found:
        report.fact(f"{manager}: {package} installed, version {found}")
    else:
        report.fact(f"{manager}: {package} is not installed")


def _linux_status(report: Report, found: list[str]) -> None:
    if "apt" in found:
        result = commands.run(["apt", "list", "--upgradable"], timeout=60)
        if report.command(result, "apt pending updates", "apt"):
            _updates(report, parse_apt_upgradable(result.stdout), "apt")
        status = commands.run(["dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${Package}\t${Version}\n"], timeout=60)
        if report.command(status, "broken packages", "dpkg-query"):
            broken = parse_dpkg_status(status.stdout)
            report.data["broken"] = broken
            for row in broken[:20]:
                state = DPKG_STATES.get(row["status"][1:2], row["status"])
                report.flag(f"package {row['name']} {row['version']} is {state} (status {row['status']}): "
                            "sys_fix repair_packages (dpkg --configure -a)")
            if not broken:
                report.fact("dpkg: no package in a broken state")
        held = commands.run(["apt-mark", "showhold"], timeout=20)
        if report.command(held, "held packages", "apt-mark"):
            names = held.stdout.split()
            report.data["held"] = names
            report.fact(f"held packages (never upgraded): {', '.join(names) if names else 'none'}")
    if "dnf" in found or "yum" in found:
        manager = "dnf" if "dnf" in found else "yum"
        result = commands.run([manager, "check-update", "--cacheonly", "-q"], timeout=90)
        report.source(result.display)
        if result.code in (0, 100):
            report.used(manager)
            _updates(report, parse_dnf_check_update(result.stdout), manager)
        else:
            report.skip(f"{manager} pending updates", result.problem() or "no local metadata cache")
    if "pacman" in found:
        result = commands.run(["pacman", "-Qu"], timeout=30)
        report.source(result.display)
        if result.code in (0, 1):
            report.used("pacman")
            _updates(report, parse_pacman_qu(result.stdout), "pacman")
    if "zypper" in found:
        result = commands.run(["zypper", "--no-refresh", "-q", "list-updates"], timeout=90)
        if report.command(result, "zypper pending updates", "zypper"):
            _updates(report, parse_zypper_updates(result.stdout), "zypper")
    for manager in ("flatpak", "snap"):
        if manager in found:
            report.skip(f"{manager} pending updates", "checking them contacts the online store (not done by a "
                        "read-only diagnosis)")
    for manager in ("apt", "pacman", "zypper"):
        if manager not in found:
            continue
        state = lock_state(manager)
        report.source("/proc/locks" if manager == "apt" else state["path"])
        report.data.setdefault("locks", {})[manager] = state
        if state["locked"] and state["holder"]:
            report.flag(f"{manager} is locked by {state['holder']} (wait for it to finish; do not remove the lock)")
        elif state["stale"]:
            report.flag(f"{manager}: stale lock {state['path']} (no process holds it): sys_fix release_lock")
        else:
            report.fact(f"{manager}: not locked")


def collect(os_name: str, package: str = "") -> Report:
    report = Report("sys_packages", os_name)
    package = (package or "").strip()
    if package and not valid_package(package):
        report.skip("package", f"'{package[:60]}' is not a valid package name")
        return report
    found = managers(os_name)
    report.data["managers"] = found
    report.fact(f"package managers found: {', '.join(found) if found else 'none'}")
    if not found:
        hint = {"windows": "winget (App Installer from the Microsoft Store)",
                "macos": "Homebrew (https://brew.sh)"}.get(os_name, "a package manager")
        report.skip("packages", f"no package manager found; the usual free one here is {hint}")
        return report
    if package:
        for manager in found:
            _version(report, manager, package)
        return report
    if os_name == "linux":
        _linux_status(report, found)
    elif os_name == "macos":
        result = commands.run(["brew", "outdated", "--json=v2"], timeout=60)
        if report.command(result, "Homebrew pending updates", "brew"):
            try:
                _updates(report, parse_brew_outdated(result.stdout), "brew")
            except ValueError:
                report.skip("Homebrew pending updates", "unreadable output")
        report.skip("macOS system updates", "`softwareupdate -l` contacts Apple's servers: run it when the user "
                    "agrees")
    else:
        report.skip("winget pending updates", "`winget upgrade` contacts the winget sources online: run it when the "
                    "user agrees")
    return report


def installed_version(report: Report) -> str:
    """The first installed version of a sys_packages version report ("" = not installed)."""
    for value in (report.data.get("versions") or {}).values():
        if value:
            return value
    return ""
