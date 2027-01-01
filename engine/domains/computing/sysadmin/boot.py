"""
sys_boot: the last boots, how long the boot took and which services slowed it, and the errors of the previous boot
(why it ended: a crash, a power cut, a clean shutdown).

  Linux    systemd-analyze / systemd-analyze blame, journalctl --list-boots, journalctl -b -1 -p err
  Windows  System log events 6005 / 6006 / 6008 / 41 / 1074 and the boot-performance event 100
  macOS    last reboot, "Previous shutdown cause" in the unified log
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from engine.domains.computing.sysadmin import commands, logs
from engine.domains.computing.sysadmin.report import Report

BLAME_SHOWN = 10
SLOW_SERVICE_SHARE = 0.25         # a service taking a quarter of the userspace boot time or more...
SLOW_SERVICE_MIN_S = 5.0          # ...and at least this long
MACOS_CAUSES = {5: "normal shutdown", 3: "hard shutdown (power button held)", 0: "power loss",
                -3: "overheating (multiple temperature sensors)", -60: "bad master directory block / disk",
                -62: "watchdog timeout (system hang)", -64: "kernel panic", -128: "unknown (often memory)",
                -20: "battery / power (T2)", 7: "CPU thread error", -71: "SO-DIMM memory temperature"}


def _seconds(text: str) -> float:
    """systemd time spans: "1min 1.407s", "6.267s", "512ms", "1h 2min"."""
    total = 0.0
    for value, unit in re.findall(r"([\d.]+)\s*(h|min|ms|s|us|µs)", text):
        total += float(value) * {"h": 3600, "min": 60, "s": 1, "ms": 0.001, "us": 1e-6, "µs": 1e-6}[unit]
    return total


def parse_analyze(text: str) -> dict[str, float]:
    parts = {}
    line = text.splitlines()[0] if text else ""
    for value, name in re.findall(r"([\dhmins. ]+?) \((firmware|loader|kernel|initrd|userspace)\)", line):
        parts[name] = _seconds(value)
    total = re.search(r"= ([\dhmins. ]+?)\s*$", line)
    if total:
        parts["total"] = _seconds(total.group(1))
    return parts


def parse_blame(text: str) -> list[tuple[str, float]]:
    rows = []
    for line in text.splitlines():
        match = re.match(r"^\s*(.+?s)\s+(\S+)$", line)
        if match:
            rows.append((match.group(2), _seconds(match.group(1))))
    return rows


def parse_list_boots(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    if text.startswith("["):
        return [{"index": row.get("index"), "first": int(row.get("first_entry") or 0) / 1e6,
                 "last": int(row.get("last_entry") or 0) / 1e6} for row in json.loads(text)]
    return []


def collect_linux(report: Report) -> None:
    result = commands.run(["systemd-analyze"], timeout=30)
    times = {}
    if report.command(result, "boot time", "systemd-analyze"):
        times = parse_analyze(result.stdout)
        report.data["boot_time"] = times
        report.fact("last boot took " + ", ".join(f"{name} {value:.1f} s" for name, value in times.items()))
    blame = commands.run(["systemd-analyze", "blame", "--no-pager"], timeout=30)
    if report.command(blame, "slowest services", "systemd-analyze"):
        rows = parse_blame(blame.stdout)
        report.data["blame"] = rows[:BLAME_SHOWN]
        report.fact("slowest units at boot: " + ", ".join(f"{name} {seconds:.1f} s"
                                                          for name, seconds in rows[:BLAME_SHOWN]))
        userspace = times.get("userspace") or 0
        for name, seconds in rows[:BLAME_SHOWN]:
            if seconds >= SLOW_SERVICE_MIN_S and userspace and seconds >= SLOW_SERVICE_SHARE * userspace:
                note = (" (runs in the background after login: it delays nothing visible)"
                        if name.startswith(("apt-daily", "man-db", "fstrim", "logrotate", "snapd.seeded")) else "")
                report.flag(f"{name} took {seconds:.1f} s of a {userspace:.1f} s userspace boot{note}")
    boots = commands.run(["journalctl", "--list-boots", "-o", "json", "--no-pager"], timeout=30)
    if report.command(boots, "last boots", "journalctl"):
        rows = parse_list_boots(boots.stdout)[-5:]
        report.data["boots"] = rows
        report.fact("last boots: " + "; ".join(
            f"{datetime.fromtimestamp(row['first']).strftime('%Y-%m-%d %H:%M')} → "
            f"{datetime.fromtimestamp(row['last']).strftime('%Y-%m-%d %H:%M')}" for row in rows))
    previous = commands.run(["journalctl", "-b", "-1", "-p", "3", "-o", "json", "--no-pager", "-q", "-n", "1000"],
                            timeout=60)
    if report.command(previous, "previous boot errors", "journalctl"):
        entries = logs.parse_journal_json(previous.stdout)
        report.fact(f"previous boot: {len(entries)} error entries")
        sub = Report("sys_boot", report.os_name)
        logs.summarise(sub, entries, 3)
        report.facts += [f"previous boot: {fact}" for fact in sub.facts[1:12]]
        report.flags += [f"previous boot: {flag}" for flag in sub.flags]
        if entries and not any(word in entries[-1].message.lower() for word in ("shutdown", "power")):
            report.fact(f"last error before that boot ended: {entries[-1].source}: {entries[-1].message[:200]}")


WINDOWS_SCRIPT = (
    "$e = Get-WinEvent -FilterHashtable @{LogName='System'; Id=@(6005,6006,6008,41,1074); "
    "StartTime=(Get-Date).AddDays(-30)} -MaxEvents 60 -ErrorAction SilentlyContinue | ForEach-Object { "
    "[pscustomobject]@{time=$_.TimeCreated.ToString('o'); id=$_.Id; message=(($_.Message -split \"`n\")[0])} }; "
    "$p = Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Diagnostics-Performance/Operational'; Id=100} "
    "-MaxEvents 5 -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{time=$_.TimeCreated.ToString('o'); "
    "boot_ms=([xml]$_.ToXml()).Event.EventData.Data | Where-Object { $_.Name -eq 'BootTime' } | "
    "ForEach-Object { $_.'#text' }} }; [pscustomobject]@{events=@($e); boots=@($p)} | ConvertTo-Json -Depth 4 -Compress")
WINDOWS_EVENTS = {6005: "started", 6006: "clean shutdown", 6008: "UNEXPECTED shutdown", 41: "rebooted without a "
                  "clean shutdown (Kernel-Power 41: crash, freeze or power loss)", 1074: "restart / shutdown asked by"}


def collect_windows(report: Report) -> None:
    result = commands.run_powershell(WINDOWS_SCRIPT, timeout=60)
    if not report.command(result, "boot events", "Get-WinEvent"):
        return
    data = json.loads(result.stdout.strip() or "{}")
    events = data.get("events") or []
    for event in events[:15]:
        meaning = WINDOWS_EVENTS.get(int(event.get("id") or 0), "")
        line = f"{str(event.get('time'))[:16]} event {event.get('id')} {meaning}: {event.get('message', '')[:160]}"
        report.fact(line)
        if int(event.get("id") or 0) in (6008, 41):
            report.flag(line)
    for boot in data.get("boots") or []:
        if boot.get("boot_ms"):
            report.fact(f"boot of {str(boot.get('time'))[:16]} took {int(boot['boot_ms']) / 1000:.1f} s")
    if not data.get("boots"):
        report.skip("boot duration", "the Diagnostics-Performance log needs administrator rights")


def collect_macos(report: Report) -> None:
    result = commands.run(["last", "reboot"], timeout=20)
    if report.command(result, "last boots", "last"):
        lines = [line for line in result.stdout.splitlines() if line.startswith("reboot")][:5]
        report.fact("last boots: " + "; ".join(" ".join(line.split()[2:]) for line in lines))
    causes = commands.run(["log", "show", "--style", "ndjson", "--last", "7d", "--predicate",
                           'eventMessage CONTAINS "Previous shutdown cause"'], timeout=120)
    if report.command(causes, "shutdown causes", "log show"):
        for entry in logs.parse_log_ndjson(causes.stdout)[-5:]:
            match = re.search(r"Previous shutdown cause: (-?\d+)", entry.message)
            if match:
                code = int(match.group(1))
                text = MACOS_CAUSES.get(code, "see Apple's list of shutdown causes")
                line = f"{logs._clock(entry.time)} previous shutdown cause {code}: {text}"
                report.fact(line)
                if code not in (5,):
                    report.flag(line)


def collect(os_name: str) -> Report:
    report = Report("sys_boot", os_name)
    {"windows": collect_windows, "macos": collect_macos}.get(os_name, collect_linux)(report)
    return report
