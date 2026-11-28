"""
The machine's own fault counters, read WITHOUT administrator rights (R19.3, sickness.py reads them): the memory's
error-correcting counters and each disk's SMART health. Only reads; never sudo, never a repair, never a test started;
a source that needs rights the process has not is "unknown" (None), never guessed.

PER OS
  Linux    memory: /sys/devices/system/edac/mc/mc*/ce_count, ue_count (the EDAC driver; counters since boot)
           disks:  smartctl -j -H -A /dev/<disk> ONLY when smartctl is installed AND the device node is readable by
                   this user (os.access; usually it is not: then unknown). ATA: attributes 5 reallocated, 187
                   reported uncorrectable, 197 pending, 198 offline uncorrectable; NVMe: media_errors; the overall
                   SMART status (or an NVMe critical_warning) as `failing`
  macOS    memory: unknown (no unprivileged counter); disks: `diskutil info diskN` "SMART Status" (Verified /
           Failing), no error count
  Windows  memory: unknown (the WHEA log is not a counter); disks: PowerShell Get-PhysicalDisk HealthStatus
           (Healthy / Warning / Unhealthy), no error count (Get-StorageReliabilityCounter needs rights)
  read() -> {"memory": {"errors": int | None, "uncorrected": int | None},
             "disks": {name: {"errors": int | None, "failing": bool | None}}}
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from engine.core.platform.probes import run_quick

EDAC_DIR = Path("/sys/devices/system/edac/mc")
BLOCK_DIR = Path("/sys/block")
DISK_NAME = re.compile(r"^(sd[a-z]+|hd[a-z]+|vd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")
ATA_FAULTS = (5, 187, 197, 198)              # reallocated, reported uncorrectable, pending, offline uncorrectable
SMART_OPEN_FAILED = 0x02                     # smartctl exit bit 1: the device could not be opened (rights)
TIMEOUT_S = 8.0


def _number(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def linux_memory(root: Path = EDAC_DIR) -> dict:
    """The EDAC counters summed over the memory controllers (None without the driver)."""
    corrected = uncorrected = None
    for folder in sorted(root.glob("mc[0-9]*")):
        ce, ue = _number(folder / "ce_count"), _number(folder / "ue_count")
        if ce is not None:
            corrected = (corrected or 0) + ce
        if ue is not None:
            uncorrected = (uncorrected or 0) + ue
    errors = None if corrected is None and uncorrected is None else (corrected or 0) + (uncorrected or 0)
    return {"errors": errors, "uncorrected": uncorrected}


def linux_disks(root: Path = BLOCK_DIR) -> list[str]:
    """The physical disks (not loops, partitions or removable media)."""
    found = []
    for folder in sorted(root.glob("*")):
        if DISK_NAME.match(folder.name) and (folder / "removable").exists():
            if (folder / "removable").read_text().strip() != "1":
                found.append(folder.name)
    return found


def smart_of(report: dict) -> dict:
    """The fault count and the failing flag of one smartctl -j report."""
    errors, failing = None, None
    status = report.get("smart_status") or {}
    if "passed" in status:
        failing = not bool(status["passed"])
    table = ((report.get("ata_smart_attributes") or {}).get("table")) or []
    counted = [int((item.get("raw") or {}).get("value") or 0) for item in table if item.get("id") in ATA_FAULTS]
    if counted:
        errors = sum(counted)
    nvme = report.get("nvme_smart_health_information_log") or {}
    if "media_errors" in nvme:
        errors = (errors or 0) + int(nvme.get("media_errors") or 0)
    if nvme.get("critical_warning"):
        failing = True
    return {"errors": errors, "failing": failing}


async def linux_smart(name: str, dev: Path = Path("/dev")) -> dict:
    """smartctl only when it runs without root here: installed and the node readable; else unknown."""
    node = dev / name
    if not shutil.which("smartctl") or not os.access(node, os.R_OK):
        return {"errors": None, "failing": None}
    code, output = await run_quick(["smartctl", "-j", "-H", "-A", str(node)], timeout=TIMEOUT_S)
    if code is None or code & SMART_OPEN_FAILED:
        return {"errors": None, "failing": None}
    try:
        return smart_of(json.loads(output or "{}"))
    except (ValueError, TypeError, AttributeError):
        return {"errors": None, "failing": None}


def mac_status(text: str) -> bool | None:
    match = re.search(r"SMART Status:\s*(\w+)", text or "")
    if not match:
        return None
    word = match.group(1).lower()
    return True if word.startswith("fail") else (False if word == "verified" else None)


async def mac_disks() -> dict:
    found = {}
    code, output = await run_quick(["diskutil", "list", "physical"], timeout=TIMEOUT_S)
    for name in re.findall(r"^/dev/(disk\d+)", output or "", re.M) if code == 0 else []:
        _, info = await run_quick(["diskutil", "info", name], timeout=TIMEOUT_S)
        found[name] = {"errors": None, "failing": mac_status(info)}
    return found


def windows_status(text: str) -> dict:
    try:
        rows = json.loads(text or "[]")
    except ValueError:
        return {}
    rows = [rows] if isinstance(rows, dict) else rows
    found = {}
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        health = str((row or {}).get("HealthStatus") or "").lower()
        failing = True if health in ("warning", "unhealthy", "1", "2") else (False if health in ("healthy", "0") else None)
        found[f"disk{index}"] = {"errors": None, "failing": failing}
    return found


async def windows_disks() -> dict:
    code, output = await run_quick(["powershell", "-NoProfile", "-Command",
                                    "Get-PhysicalDisk | Select-Object HealthStatus | ConvertTo-Json"], timeout=TIMEOUT_S)
    return windows_status(output) if code == 0 else {}


async def read() -> dict:
    """The fault counters of this machine (see the module docstring); every unknown stays None."""
    if sys.platform.startswith("linux"):
        disks = {name: await linux_smart(name) for name in linux_disks()}
        return {"memory": linux_memory(), "disks": disks}
    if sys.platform == "darwin":
        return {"memory": {"errors": None, "uncorrected": None}, "disks": await mac_disks()}
    if sys.platform.startswith("win"):
        return {"memory": {"errors": None, "uncorrected": None}, "disks": await windows_disks()}
    return {"memory": {"errors": None, "uncorrected": None}, "disks": {}}


__all__ = ["read", "linux_memory", "linux_disks", "linux_smart", "smart_of", "mac_status", "windows_status"]
