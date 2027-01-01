"""
sys_hardware: PCI and USB devices, devices without a working driver, loaded kernel modules.

  Linux    lspci -nnk (driver in use / available modules), lsusb, lsmod (pciutils, usbutils, kmod)
  Windows  Win32_PnPEntity with a Device Manager problem code (ConfigManagerErrorCode)
  macOS    system_profiler -json (PCI, USB, graphics; Apple's own drivers)

A device "without a driver" is flagged only for the classes that need one to work (network, graphics, audio, storage,
USB controllers, Bluetooth, cameras): bridges and signal-processing functions often have none by design.
"""

from __future__ import annotations

import json
import re
from typing import Any

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.report import Report

NEEDS_DRIVER = re.compile(r"Network|Ethernet|Wireless|VGA|3D controller|Display|Audio|Multimedia|SATA|NVMe|"
                          r"Non-Volatile|RAID|USB controller|Bluetooth|Camera|Serial bus", re.I)
# Device Manager problem codes (ConfigManagerErrorCode) -> meaning
WINDOWS_PROBLEMS = {1: "not configured correctly", 3: "driver may be corrupted", 10: "cannot start",
                    12: "not enough free resources", 14: "needs a restart", 18: "drivers must be reinstalled",
                    19: "registry problem", 21: "being removed", 22: "disabled", 24: "not present or not working",
                    28: "NO DRIVER installed", 31: "not working (driver could not be loaded)",
                    32: "driver service disabled", 37: "driver failed to initialise", 39: "driver corrupted or "
                    "missing", 43: "stopped by Windows after reporting a problem", 45: "not connected",
                    52: "driver signature cannot be verified"}
MODULE_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def parse_lspci_k(text: str) -> list[dict[str, Any]]:
    devices, current = [], None
    for line in text.splitlines():
        if line and not line[0].isspace():
            match = re.match(r"^(\S+) ([^:]+): (.*)$", line)
            if not match:
                continue
            current = {"slot": match.group(1), "class": re.sub(r" \[[0-9a-f]{4}\]$", "", match.group(2)),
                       "name": match.group(3), "driver": "", "modules": []}
            devices.append(current)
        elif current is not None:
            key, _, value = line.strip().partition(": ")
            if key == "Kernel driver in use":
                current["driver"] = value.strip()
            elif key == "Kernel modules":
                current["modules"] = [part.strip() for part in value.split(",") if part.strip()]
    return devices


def parse_lsusb(text: str) -> list[dict[str, str]]:
    rows = []
    for line in text.splitlines():
        match = re.match(r"^Bus (\d+) Device (\d+): ID ([0-9a-f]{4}:[0-9a-f]{4}) ?(.*)$", line)
        if match:
            rows.append({"bus": match.group(1), "device": match.group(2), "id": match.group(3),
                         "name": match.group(4).strip()})
    return rows


def parse_lsmod(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 3 and parts[1].isdigit():
            rows.append({"name": parts[0], "size": int(parts[1]), "used": int(parts[2]) if parts[2].isdigit() else 0,
                         "by": parts[3].split(",") if len(parts) > 3 else []})
    return rows


def parse_windows_pnp(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    if not text:
        return []
    data = json.loads(text)
    return [row for row in (data if isinstance(data, list) else [data]) if isinstance(row, dict)]


def collect_linux(report: Report, module: str) -> None:
    result = commands.run(["lspci", "-nnk"], timeout=20)
    if report.command(result, "PCI devices", "lspci"):
        devices = parse_lspci_k(result.stdout)
        report.data["pci"] = devices
        report.fact(f"{len(devices)} PCI devices")
        for device in devices:
            if NEEDS_DRIVER.search(device["class"]):
                driver = device["driver"] or "NONE"
                report.fact(f"{device['slot']} {device['class']}: {device['name']} — driver {driver}"
                            + (f" (modules: {', '.join(device['modules'])})" if device["modules"] else ""))
                if not device["driver"]:
                    hint = (f"a module exists ({', '.join(device['modules'])}) but is not bound: check the "
                            "kernel log / blacklist") if device["modules"] else "no driver module found for it"
                    report.flag(f"{device['class']} {device['name']} has NO driver in use: {hint}")
    result = commands.run(["lsusb"], timeout=20)
    if report.command(result, "USB devices", "lsusb"):
        rows = parse_lsusb(result.stdout)
        report.data["usb"] = rows
        report.fact(f"USB devices ({len(rows)}): " + ", ".join(
            f"{row['name'] or row['id']} [{row['id']}]" for row in rows if "root hub" not in row["name"]))
    result = commands.run(["lsmod"], timeout=10)
    if report.command(result, "kernel modules", "lsmod"):
        modules = parse_lsmod(result.stdout)
        report.data["modules"] = len(modules)
        report.fact(f"{len(modules)} kernel modules loaded")
        if module:
            match = [row for row in modules if row["name"] == module.replace("-", "_")]
            report.fact(f"module {module}: " + (f"LOADED, used by {match[0]['used']} "
                                                f"({', '.join(match[0]['by']) or '-'})" if match else "NOT loaded"))
            report.data["module_loaded"] = bool(match)


WINDOWS_SCRIPT = (
    "Get-CimInstance Win32_PnPEntity | Where-Object { $_.ConfigManagerErrorCode -ne 0 } | "
    "Select-Object Name, PNPClass, ConfigManagerErrorCode, Status, DeviceID | ConvertTo-Json -Compress")


def collect_windows(report: Report) -> None:
    result = commands.run_powershell(WINDOWS_SCRIPT, timeout=60)
    if not report.command(result, "devices with a problem", "Win32_PnPEntity (Device Manager)"):
        return
    rows = parse_windows_pnp(result.stdout)
    report.data["problems"] = rows
    if not rows:
        report.fact("Device Manager: no device with a problem")
    for row in rows:
        code = int(row.get("ConfigManagerErrorCode") or 0)
        meaning = WINDOWS_PROBLEMS.get(code, "problem")
        line = f"{row.get('Name') or row.get('DeviceID')} ({row.get('PNPClass') or '?'}): code {code}, {meaning}"
        if code in (22, 45):
            report.fact(line)
        else:
            report.flag(line)


def collect_macos(report: Report) -> None:
    result = commands.run(["system_profiler", "-json", "-detailLevel", "mini", "SPHardwareDataType",
                           "SPPCIDataType", "SPUSBDataType", "SPDisplaysDataType"], timeout=90)
    if not report.command(result, "hardware", "system_profiler"):
        return
    try:
        data = json.loads(result.stdout)
    except ValueError:
        report.skip("hardware", "unreadable system_profiler output")
        return
    for item in data.get("SPHardwareDataType", []):
        report.fact(f"model: {item.get('machine_model', '?')} {item.get('machine_name', '')}, chip "
                    f"{item.get('chip_type') or item.get('cpu_type', '?')}, memory {item.get('physical_memory', '?')}")
    for item in data.get("SPDisplaysDataType", []):
        report.fact(f"graphics: {item.get('sppci_model') or item.get('_name')}")
    usb: list[str] = []

    def walk(items: list) -> None:
        for item in items or []:
            if isinstance(item, dict):
                if item.get("_name") and "_items" not in item:
                    usb.append(str(item["_name"]))
                walk(item.get("_items") or [])

    walk(data.get("SPUSBDataType", []))
    report.fact(f"USB devices ({len(usb)}): {', '.join(usb[:30])}")
    for item in data.get("SPPCIDataType", []):
        report.fact(f"PCI: {item.get('_name')} — driver {item.get('sppci_driver_installed', '?')}")
        if str(item.get("sppci_driver_installed", "")).lower() == "no":
            report.flag(f"PCI device {item.get('_name')} has no driver installed")


def collect(os_name: str, module: str = "") -> Report:
    report = Report("sys_hardware", os_name)
    module = (module or "").strip()
    if module and not MODULE_PATTERN.match(module):
        report.skip("module", f"'{module[:60]}' is not a valid module name")
        module = ""
    if os_name == "windows":
        collect_windows(report)
    elif os_name == "macos":
        collect_macos(report)
    else:
        collect_linux(report, module)
    return report
