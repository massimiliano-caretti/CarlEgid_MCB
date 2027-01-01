"""The actions sys_fix knows, their limits, the Plan of one fix and the argument helpers."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from engine.domains.computing.sysadmin import commands, packages, services
from engine.domains.computing.sysadmin.report import Report
from engine.storage.output_names import free_file


SERVICE_ACTIONS = ("restart_service", "start_service", "stop_service", "enable_service", "disable_service")
PACKAGE_ACTIONS = ("install_package", "update_package", "remove_package", "clean_package_cache",
                   "autoremove_packages")
ACTIONS: dict[str, str] = {
    "restart_service": "restart a service (name; scope system|user)",
    "start_service": "start a service",
    "stop_service": "stop a service",
    "enable_service": "start a service at boot",
    "disable_service": "do not start a service at boot",
    "install_package": "install a package (package; manager optional)",
    "update_package": "update one package (pacman: the whole system, partial upgrades are unsupported)",
    "remove_package": "uninstall a package (snap: revision optional)",
    "clean_package_cache": "delete the downloaded package files of the package manager's cache",
    "autoremove_packages": "remove packages nothing needs any more (old kernels included)",
    "vacuum_journal": "shrink the systemd journal to a size (size, e.g. 500M) — Linux",
    "release_lock": "remove a STALE package-manager lock (only when no process holds it)",
    "flush_dns": "empty the DNS cache",
    "renew_dhcp": "ask the router for a new address (interface)",
    "reload_connection": "re-activate a network connection (connection / interface)",
    "end_process": "end a process (pid; force optional) — never CarlEgid's own",
    "repair_packages": "finish interrupted package installs (dpkg --configure -a; apt-get install -f)",
    "repair_system": "repair Windows system files (DISM /RestoreHealth, then sfc /scannow)",
    "edit_config": "replace one exact text in a configuration file (path, find, replace): diff shown, backup kept",
    # the Linux technician's fixes (sysadmin.technician on; owner's OK 2026-12-22): each name validated against what
    # the technician's read-only probes find now
    "audio_output": "make a sound output the default (name: the sink name with pactl, the node id with wpctl)",
    "alsa_unmute": "turn on an ALSA mixer switch of the default output's card (name: the control, e.g. Speaker)",
    "rfkill_unblock": "turn a radio's software switch (rfkill) on (name: wifi or bluetooth)",
    "radio_on": "turn NetworkManager's Wi-Fi radio or the Bluetooth adapter on (name: wifi or bluetooth)",
    "reset_service": "forget a failed unit's failed starts and start it again (name; scope system|user)",
    "unmask_service": "unmask a masked unit so it may start again (name; scope)",
    "daemon_reload": "make systemd re-read the changed unit files (name: the unit that needs it; scope)",
}
TECHNICIAN_ACTIONS = ("audio_output", "alsa_unmute", "rfkill_unblock", "radio_on", "reset_service", "unmask_service",
                      "daemon_reload")
INTERFACE_PATTERN = re.compile(r"^(?!-)[A-Za-z0-9._:\- ]{1,64}$")         # no leading "-": never an option (review 2026-10-29)
CONNECTION_PATTERN = re.compile(r"^(?!-)[^\x00-\x1f'\"`$\\]{1,100}$")
SIZE_PATTERN = re.compile(r"^(\d{1,6})([KMG])$", re.I)
MIN_JOURNAL_BYTES = 50 * 1024 ** 2
PROTECTED_PROCESSES = {"systemd", "init", "launchd", "kernel_task", "kthreadd", "wininit.exe", "wininit", "csrss.exe",
                       "csrss", "smss.exe", "smss", "lsass.exe", "lsass", "services.exe", "services", "winlogon.exe",
                       "winlogon", "system", "registry", "dbus-daemon", "systemd-logind", "loginwindow", "WindowServer"}
ADMIN_MANAGERS = {"apt", "dnf", "yum", "pacman", "zypper", "snap"}
CONFIG_KINDS_EDITABLE = {"systemd unit", "fstab", "crontab", "desktop entry", "apt sources", "ssh config",
                         "NetworkManager profile", "netplan", "registry export", "plist", "Brewfile", "ini / conf",
                         "text"}
LONG_TIMEOUT_S = 3600.0


class FixError(ValueError):
    """The action cannot be planned (invalid argument, wrong OS, nothing to do): the reason for the model."""


@dataclass
class Plan:
    action: str
    target: str
    steps: list[list[str]]
    admin: bool
    changes: str
    undo: str
    risk: str
    recheck: Callable[[], tuple[bool, Report]]
    timeout: float = 300.0
    kind: str = "system"                         # system | uninstall | kill (the confirmation's category)
    details: list[str] = field(default_factory=list)   # extra preview lines (simulation, diff)
    local: Callable[[], str] | None = None       # in-process work instead of steps (a config edit the user may write)
    cleanup: Callable[[], None] | None = None    # removes CarlEgid's own staging files afterwards
    output: str = ""                             # the steps' output (re-checks that judge it: sfc)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _wait_until(check: Callable[[], tuple[bool, Report]], seconds: float = 6.0) -> tuple[bool, Report]:
    """Re-check now and, while it fails, a few more times (a service needs a moment to start)."""
    deadline = time.monotonic() + seconds
    passed, report = check()
    while not passed and time.monotonic() < deadline:
        time.sleep(1.0)
        passed, report = check()
    return passed, report


def _ps(script: str) -> list[str]:
    return commands.powershell_argv(script)


def _manager(os_name: str, args: dict) -> str:
    found = packages.managers(os_name)
    wanted = str(args.get("manager") or "").strip().lower()
    if wanted:
        if wanted not in found:
            raise FixError(f"package manager {wanted} not found here (found: {', '.join(found) or 'none'})")
        return wanted
    manager = packages.system_manager(os_name)
    if not manager:
        raise FixError("no package manager found on this computer")
    return manager


def _package(args: dict) -> str:
    name = str(args.get("package") or args.get("name") or "").strip()
    if not packages.valid_package(name):
        raise FixError(f"invalid package name '{name[:60]}'")
    return name


def _service(args: dict) -> str:
    name = str(args.get("name") or args.get("service") or "").strip()
    if not services.valid_name(name):
        raise FixError(f"invalid service name '{name[:60]}'")
    return name


def free_backup_name(path: Path) -> Path:
    """<file>.carlegid-bak, else .carlegid-bak.1, .2 ...: an existing backup is never overwritten."""
    return free_file(path.parent, path.name + ".carlegid-bak", "", separator=".", first=1, mkdir=False)
