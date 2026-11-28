"""Fixes of services (start / stop / restart / boot) and packages (install / update / remove / clean)."""

from __future__ import annotations

import os
from pathlib import Path

from engine.domains.computing.sysadmin import commands, packages, rechecks, services
from engine.domains.computing.sysadmin.report import Report

from engine.domains.computing.sysadmin import fixes      # names tests replace are read on the package at call time
from engine.domains.computing.sysadmin.fixes.common import (
    ADMIN_MANAGERS, FixError, Plan, _ps, _manager, _package, _service,
)


# --------------------------------------------------------------------------- #
# Services
# --------------------------------------------------------------------------- #

def _service_plan(os_name: str, action: str, args: dict) -> Plan:
    name = _service(args)
    user = str(args.get("scope") or "").lower() == "user"
    verb = action.removesuffix("_service")
    if os_name == "linux":
        prefix = ["systemctl", *(["--user"] if user else [])]
        steps = [[*prefix, verb, name]]
        admin = not user
    elif os_name == "windows":
        script = {"restart": f"Restart-Service -Name {commands.ps_quote(name)} -Force",
                  "start": f"Start-Service -Name {commands.ps_quote(name)}",
                  "stop": f"Stop-Service -Name {commands.ps_quote(name)} -Force",
                  "enable": f"Set-Service -Name {commands.ps_quote(name)} -StartupType Automatic",
                  "disable": f"Set-Service -Name {commands.ps_quote(name)} -StartupType Disabled"}[verb]
        steps, admin = [_ps(script)], True
    else:
        domain = f"gui/{os.getuid()}" if user and hasattr(os, "getuid") else "system"
        target = f"{domain}/{name}"
        steps = [{"restart": ["launchctl", "kickstart", "-k", target], "start": ["launchctl", "kickstart", target],
                  "stop": ["launchctl", "kill", "SIGTERM", target], "enable": ["launchctl", "enable", target],
                  "disable": ["launchctl", "disable", target]}[verb]]
        admin = not user
    undo = {"restart": "nothing to undo (the service was restarted)", "start": f"stop_service {name}",
            "stop": f"start_service {name}", "enable": f"disable_service {name}",
            "disable": f"enable_service {name}"}[verb]
    changes = {"restart": f"{name} is stopped and started again (its connections / jobs are interrupted)",
               "start": f"{name} starts now", "stop": f"{name} stops now (whatever depends on it stops working)",
               "enable": f"{name} will start at every boot", "disable": f"{name} will no longer start at boot"}[verb]
    risk = ("low" if verb in ("start", "enable") else
            "medium: stopping or disabling a system service (network, display, login) can cut this session off")

    def check() -> tuple[bool, Report]:
        report = services.collect(os_name, name)
        if verb in ("enable", "disable"):
            return services.boot_state_of(report, os_name) == ("enabled" if verb == "enable" else "disabled"), report
        state = services.state_of(report, os_name)
        return (state == "active") if verb in ("restart", "start") else (state != "active"), report

    return Plan(action, name, steps, admin, changes, undo, risk, lambda: fixes._wait_until(check), timeout=120)


# --------------------------------------------------------------------------- #
# Packages
# --------------------------------------------------------------------------- #

def _install_argv(manager: str, package: str) -> list[str]:
    return {"apt": ["apt-get", "install", "-y", package], "dnf": ["dnf", "install", "-y", package],
            "yum": ["yum", "install", "-y", package],
            "pacman": ["pacman", "-S", "--noconfirm", "--needed", package],
            "zypper": ["zypper", "--non-interactive", "install", package],
            "flatpak": ["flatpak", "install", "-y", "--noninteractive", package], "snap": ["snap", "install", package],
            "winget": ["winget", "install", "--id", package, "-e", "--accept-package-agreements",
                       "--accept-source-agreements", "--disable-interactivity"],
            "brew": ["brew", "install", package]}[manager]


def _remove_argv(manager: str, package: str, revision: str = "") -> list[str]:
    if manager == "snap" and revision:
        return ["snap", "remove", package, f"--revision={revision}"]
    return {"apt": ["apt-get", "remove", "-y", package], "dnf": ["dnf", "remove", "-y", package],
            "yum": ["yum", "remove", "-y", package], "pacman": ["pacman", "-R", "--noconfirm", package],
            "zypper": ["zypper", "--non-interactive", "remove", package],
            "flatpak": ["flatpak", "uninstall", "-y", "--noninteractive", package], "snap": ["snap", "remove", package],
            "winget": ["winget", "uninstall", "--id", package, "-e", "--disable-interactivity"],
            "brew": ["brew", "uninstall", package]}[manager]


def _simulate(manager: str, argv: list[str]) -> list[str]:
    """What apt / dnf would change (a dry run that needs no rights): lines for the preview."""
    if manager == "apt":
        result = commands.run(["apt-get", "-s", *argv[1:]], timeout=60)
        removed = [line.split()[1] for line in result.stdout.splitlines() if line.startswith("Remv ")]
        installed = [line.split()[1] for line in result.stdout.splitlines() if line.startswith("Inst ")]
        lines = []
        if removed:
            lines.append(f"apt would REMOVE {len(removed)}: {', '.join(removed[:40])}")
        if installed:
            lines.append(f"apt would install / upgrade {len(installed)}: {', '.join(installed[:40])}")
        return lines or ([f"apt dry run: {result.problem()}"] if not result.ok else ["apt dry run: nothing to do"])
    if manager in ("dnf", "yum"):
        result = commands.run([manager, "--assumeno", *[part for part in argv[1:] if part != "-y"]], timeout=90)
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()][-15:]
        return [f"{manager} dry run:"] + lines if lines else []
    return []


def _package_plan(os_name: str, action: str, args: dict) -> Plan:
    manager = _manager(os_name, args)
    admin = manager in ADMIN_MANAGERS
    if action == "clean_package_cache":
        argv = {"apt": ["apt-get", "clean"], "dnf": ["dnf", "clean", "packages"], "yum": ["yum", "clean", "packages"],
                "pacman": ["pacman", "-Sc", "--noconfirm"], "zypper": ["zypper", "clean", "--all"],
                "brew": ["brew", "cleanup"], "flatpak": ["flatpak", "uninstall", "--unused", "-y",
                                                         "--noninteractive"]}.get(manager)
        if not argv:
            raise FixError(f"no cache cleaning for {manager}")
        folder = {"apt": "/var/cache/apt/archives", "dnf": "/var/cache/dnf", "yum": "/var/cache/yum",
                  "pacman": "/var/cache/pacman/pkg", "zypper": "/var/cache/zypp/packages"}.get(manager, "")
        from engine.domains.computing.sysadmin.disks import _folder_total
        before = _folder_total(Path(folder)) if folder else None     # compared after the fix (review 2026-10-29)
        return Plan(action, manager, [argv], admin, f"the downloaded package files of {manager} are deleted "
                    "(installed programs are not touched)", "not reversible: the packages are downloaded again "
                    "when they are needed", "low", lambda: rechecks.cache_check(os_name, manager, folder, argv, before))
    if action == "autoremove_packages":
        argv = {"apt": ["apt-get", "autoremove", "--purge", "-y"], "dnf": ["dnf", "autoremove", "-y"],
                "yum": ["yum", "autoremove", "-y"], "brew": ["brew", "autoremove"]}.get(manager)
        if not argv:
            raise FixError(f"{manager} has no automatic removal of unused packages: remove them one by one")
        details = _simulate(manager, argv)

        def check() -> tuple[bool, Report]:
            report = Report("sys_packages", os_name)
            shown, left = rechecks.autoremove_left(manager)      # read per manager, unknown = not fixed (review 2026-10-29)
            report.source(shown)
            report.fact(f"packages still removable: {'unknown' if left is None else left}")
            return left == 0, report

        return Plan(action, manager, [argv], admin, "packages installed only as dependencies and needed by nothing "
                    "(old kernels included) are uninstalled", "reinstall any of them by name with "
                    "install_package (they are listed in the confirmation)", "low to medium: check the list",
                    check, kind="uninstall", details=details, timeout=1800)
    package = _package(args)
    if action == "install_package":
        argv = _install_argv(manager, package)
        details = _simulate(manager, argv)

        def check() -> tuple[bool, Report]:
            report = packages.collect(os_name, package)
            return bool(packages.installed_version(report)), report

        return Plan(action, package, [argv], admin, f"{package} is downloaded from the configured {manager} "
                    "repositories and installed (with its dependencies)",
                    f"remove_package {package} (manager {manager})", "low: it downloads from the internet",
                    check, details=details, timeout=1800)
    if action == "update_package":
        found = packages.collect(os_name, package)
        before, candidate = packages.installed_version(found), found.data.get("candidate", "")
        if not before:
            raise FixError(f"{package} is not installed: use install_package")
        if manager == "apt" and candidate == before:      # nothing to update: not a NOT FIXED (review 2026-10-29)
            raise FixError(f"{package} {before} is already the newest version known to apt")
        argv = {"apt": ["apt-get", "install", "--only-upgrade", "-y", package],
                "dnf": ["dnf", "upgrade", "-y", package], "yum": ["yum", "update", "-y", package],
                "pacman": ["pacman", "-Syu", "--noconfirm"],
                "zypper": ["zypper", "--non-interactive", "update", package],
                "flatpak": ["flatpak", "update", "-y", "--noninteractive", package], "snap": ["snap", "refresh", package],
                "winget": ["winget", "upgrade", "--id", package, "-e", "--accept-package-agreements",
                           "--accept-source-agreements", "--disable-interactivity"],
                "brew": ["brew", "upgrade", package]}[manager]
        details = _simulate(manager, argv)
        if manager == "pacman":
            details.insert(0, "pacman does not support updating one package alone: the WHOLE system is updated")

        def check() -> tuple[bool, Report]:
            report = packages.collect(os_name, package)
            after = packages.installed_version(report)
            report.fact(f"version before the fix: {before}, now: {after or 'not installed'}")
            return bool(after) and after != before, report

        undo = (f"apt-get install {package}={before} (if that version is still in the repositories)"
                if manager == "apt" else f"reinstall version {before} (not always available from {manager})")
        return Plan(action, package, [argv], admin, f"{package} {before} is updated to the newest version known "
                    f"to {manager}", undo, "low to medium: a new version can change behaviour", check,
                    details=details, timeout=1800)
    # remove_package
    revision = str(args.get("revision") or "").strip()
    if revision and (manager != "snap" or not revision.isdigit()):
        raise FixError("revision is only for snap packages (a number)")
    argv = _remove_argv(manager, package, revision)
    details = _simulate(manager, argv)

    def removed() -> tuple[bool, Report]:
        report = packages.collect(os_name, package)
        if revision:
            result = commands.run(["snap", "list", "--all", package], timeout=20)
            report.source(result.display)
            still = any(line.split()[2:3] == [revision] for line in result.stdout.splitlines()[1:])
            return not still, report
        return not (report.data.get("versions") or {}).get(manager), report

    return Plan(action, package + (f" rev {revision}" if revision else ""), [argv], admin,
                f"{package}{' revision ' + revision if revision else ''} is uninstalled by {manager}",
                f"install_package {package} (manager {manager}); its settings may be lost with --purge-like removals",
                "medium: programs that need it stop working", removed, kind="uninstall", details=details,
                timeout=900)
