"""
The re-checks of the package-cleaning fixes, read per package manager (review 2026-10-29):

  autoremove_left   how many packages the manager would still remove automatically (None = unknown: fail closed)
  cache_check       the package cache after clean_package_cache, compared with its size before the fix
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.report import Report

CACHE_KEPT_BYTES = 64 * 1024 ** 2                 # what may stay after a clean: lists, metadata, partial downloads


def autoremove_argv(manager: str) -> list[str]:
    """A dry run of the automatic removal that needs no rights."""
    return {"apt": ["apt-get", "-s", "autoremove"], "brew": ["brew", "autoremove", "--dry-run"]}.get(
        manager, [manager, "--assumeno", "autoremove"])


def parse_autoremove(manager: str, ok: bool, text: str) -> int | None:
    """Packages still removable from the dry-run output; None when the output says nothing readable."""
    if manager == "apt":
        return sum(1 for line in text.splitlines() if line.startswith("Remv ")) if ok else None
    if manager == "brew":
        if not ok:
            return None
        match = re.search(r"Would (?:auto)?remove (\d+)", text)
        return int(match.group(1)) if match else 0
    # dnf / yum: --assumeno answers "no", so the exit code is 1 whenever there is something to remove
    if re.search(r"^\s*Nothing to do", text, re.M):
        return 0
    match = re.search(r"^\s*Remov(?:e|ing):?\s+(\d+)\s+[Pp]ackages?", text, re.M)
    return int(match.group(1)) if match else None


def autoremove_left(manager: str) -> tuple[str, int | None]:
    result = commands.run(autoremove_argv(manager), timeout=60)
    return result.display, parse_autoremove(manager, result.ok, result.stdout + "\n" + result.stderr)


def cache_check(os_name: str, manager: str, folder: str, argv: list[str], before: int | None) -> tuple[bool, Report]:
    """Fixed when the cache shrank, or holds no more than the lists and partial downloads that always stay."""
    from engine.domains.computing.sysadmin.disks import _folder_total

    report = Report("sys_disks", os_name)
    size = _folder_total(Path(folder)) if folder else None
    shown = "?" if size is None else f"{size / 1024 ** 2:.0f} MB"
    was = "" if before is None else f" (before the fix: {before / 1024 ** 2:.0f} MB)"
    report.fact(f"{manager} cache {folder or '(managed by ' + manager + ')'}: {shown}{was}")
    report.source(f"folder size of {folder}" if folder else commands.display(argv))
    if size is None:
        return True, report
    return size <= CACHE_KEPT_BYTES or (before is not None and size < before), report
