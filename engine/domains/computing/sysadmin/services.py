"""
sys_services: the failed services of the computer, or the state of one service with its last exit and its recent log
lines.

  Linux    systemctl list-units --failed / show <unit> (+ the --user manager), journalctl -u <unit>
  Windows  Get-CimInstance Win32_Service (automatic services not running, exit codes), the Service Control Manager
           events of the System log
  macOS    launchctl list (non-zero last exit status) / launchctl print system/<label> (or the user's gui/<uid>)

A service name is validated before it reaches any command (letters, digits and . _ - @ : only).
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from engine.domains.computing.sysadmin import commands, logs
from engine.domains.computing.sysadmin.report import Report

NAME_PATTERN = re.compile(r"^(?!-)[A-Za-z0-9@:._\-]{1,200}$")      # no leading "-": never an option (review 2026-10-29)
SHOW_PROPERTIES = ("Id", "Description", "LoadState", "ActiveState", "SubState", "UnitFileState", "Result",
                   "ExecMainStatus", "ExecMainCode", "ExecMainExitTimestamp", "ActiveEnterTimestamp",
                   "InactiveEnterTimestamp", "NRestarts", "MainPID", "FragmentPath", "MemoryCurrent")
RESTARTS_HIGH = 3
LOG_LINES = 20


def valid_name(name: str) -> bool:
    return bool(NAME_PATTERN.match(name or ""))


# --------------------------------------------------------------------------- #
# Linux (systemd)
# --------------------------------------------------------------------------- #

def parse_list_units(text: str) -> list[dict[str, str]]:
    """`systemctl list-units --output=json`, or the plain text of an older systemd (--plain --no-legend)."""
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        return [row for row in json.loads(text) if isinstance(row, dict)]
    rows = []
    for line in text.splitlines():
        parts = line.lstrip("● *").split(None, 4)
        if len(parts) >= 4:
            rows.append({"unit": parts[0], "load": parts[1], "active": parts[2], "sub": parts[3],
                         "description": parts[4] if len(parts) > 4 else ""})
    return rows


def parse_show(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip()
    return values


def _unit_facts(report: Report, show: dict[str, str], scope: str) -> None:
    name = show.get("Id", "?")
    state = f"{show.get('ActiveState', '?')} ({show.get('SubState', '?')})"
    report.fact(f"{name} [{scope}]: {state}, start at boot: {show.get('UnitFileState') or '?'}, "
                f"description: {show.get('Description', '')}")
    since = show.get("ActiveEnterTimestamp") if show.get("ActiveState") == "active" else show.get(
        "InactiveEnterTimestamp")
    if since:
        report.fact(f"in this state since {since}")
    if show.get("MainPID") not in (None, "", "0"):
        report.fact(f"main process pid {show['MainPID']}")
    if show.get("FragmentPath"):
        report.fact(f"unit file: {show['FragmentPath']}")
    report.fact(f"last result: {show.get('Result', '?')}, last exit status {show.get('ExecMainStatus', '?')}, "
                f"restarts {show.get('NRestarts', '0')}")
    report.data["unit"] = {key: show.get(key, "") for key in SHOW_PROPERTIES}
    if show.get("ActiveState") == "failed":
        report.flag(f"{name} FAILED (result {show.get('Result', '?')}, exit status {show.get('ExecMainStatus', '?')})")
    elif show.get("Result") not in (None, "", "success"):
        report.flag(f"{name}: last result {show.get('Result')}")
    if show.get("UnitFileState") == "enabled" and show.get("ActiveState") == "inactive":
        report.flag(f"{name} is enabled at boot but not running")
    try:
        if int(show.get("NRestarts") or 0) >= RESTARTS_HIGH:
            report.flag(f"{name} restarted {show['NRestarts']} times (crash loop?)")
    except ValueError:
        pass


def _similar_units(report: Report, name: str, user: bool) -> None:
    stem = re.sub(r"\.[a-z]+$", "", name)
    argv = ["systemctl", *(["--user"] if user else []), "list-unit-files", f"*{stem}*", "--output=json", "--no-pager"]
    result = commands.run(argv, timeout=15)
    if result.ok and result.stdout.strip().startswith("["):
        names = [row.get("unit_file", "") for row in json.loads(result.stdout) if isinstance(row, dict)]
        if names:
            report.fact("units with a similar name: " + ", ".join(names[:12]))


def linux_one(report: Report, name: str) -> None:
    found = False
    for user in (False, True):
        argv = ["systemctl", *(["--user"] if user else []), "show", name, "-p", ",".join(SHOW_PROPERTIES),
                "--no-pager"]
        result = commands.run(argv, timeout=15)
        if not report.command(result, f"service {name}", "systemctl"):
            return
        show = parse_show(result.stdout)
        if show.get("LoadState") in ("not-found", "") and show.get("ActiveState") in ("inactive", ""):
            continue
        found = True
        _unit_facts(report, show, "user" if user else "system")
        journal = commands.run(["journalctl", "-o", "json", "--no-pager", "-q", "-n", str(LOG_LINES),
                                *(["--user"] if user else []), "-u", name], timeout=20)
        if report.command(journal, f"recent log of {name}", "journalctl"):
            _recent_lines(report, logs.parse_journal_json(journal.stdout))
        break
    if not found:
        report.fact(f"no service called {name} (system or user)")
        report.data["unit"] = {"LoadState": "not-found"}
        _similar_units(report, name, False)


def linux_failed(report: Report) -> None:
    for user in (False, True):
        argv = ["systemctl", *(["--user"] if user else []), "list-units", "--failed", "--all", "--output=json",
                "--no-pager"]
        result = commands.run(argv, timeout=15)
        if not result.ok and "--output" in (result.stderr or ""):
            argv = argv[:-2] + ["--plain", "--no-legend", "--no-pager"]
            result = commands.run(argv, timeout=15)
        if not report.command(result, "failed units" + (" (user)" if user else ""), "systemctl"):
            continue
        rows = parse_list_units(result.stdout)
        scope = "user" if user else "system"
        report.data.setdefault("failed", []).extend(row.get("unit", "") for row in rows)
        if rows:
            for row in rows:
                report.flag(f"{row.get('unit')} [{scope}] failed: {row.get('description', '')}")
        else:
            report.fact(f"no failed {scope} units")


def _recent_lines(report: Report, entries: list[logs.Entry]) -> None:
    from engine.domains.computing.sysadmin.redact import redact_text

    if not entries:
        report.fact("no recent log lines")
        return
    report.fact(f"last {len(entries)} log lines:")
    for entry in entries[-LOG_LINES:]:
        report.fact(f"  {logs._clock(entry.time)} [{logs.PRIORITIES[entry.priority]}] "
                    f"{redact_text(entry.message)[:240]}")


# --------------------------------------------------------------------------- #
# Windows
# --------------------------------------------------------------------------- #

WINDOWS_FIELDS = "Name, DisplayName, State, StartMode, ExitCode, ServiceSpecificExitCode, ProcessId, PathName"


def windows_script(name: str = "") -> str:
    if name:
        return (f"$s = Get-CimInstance Win32_Service | Where-Object {{ $_.Name -eq {commands.ps_quote(name)} -or "
                f"$_.DisplayName -eq {commands.ps_quote(name)} }} | Select-Object {WINDOWS_FIELDS}; "
                "$e = @(); if ($s) { $e = Get-WinEvent -FilterHashtable @{LogName='System'; "
                "ProviderName='Service Control Manager'; StartTime=(Get-Date).AddDays(-7)} -MaxEvents 200 "
                "-ErrorAction SilentlyContinue | Where-Object { $_.Message -like ('*' + $s.DisplayName + '*') } | "
                "Select-Object -First 20 | ForEach-Object { [pscustomobject]@{time=$_.TimeCreated.ToString('o'); "
                "level=$_.Level; message=(($_.Message -split \"`n\")[0])} } }; "
                "[pscustomobject]@{service=$s; events=@($e)} | ConvertTo-Json -Depth 4 -Compress")
    return (f"Get-CimInstance Win32_Service | Where-Object {{ $_.StartMode -eq 'Auto' -and $_.State -ne 'Running' }} "
            f"| Select-Object {WINDOWS_FIELDS} | ConvertTo-Json -Compress")


def parse_windows_services(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    if not text:
        return []
    data = json.loads(text)
    return [row for row in (data if isinstance(data, list) else [data]) if isinstance(row, dict)]


def windows_failed(report: Report) -> None:
    result = commands.run_powershell(windows_script(), timeout=30)
    if not report.command(result, "services", "Get-CimInstance Win32_Service"):
        return
    rows = parse_windows_services(result.stdout)
    report.data["failed"] = [row.get("Name") for row in rows if row.get("ExitCode") not in (0, None, 1077)]
    stopped = []
    for row in rows:
        code = row.get("ExitCode")
        if code not in (0, None, 1077):           # 1077: never started since boot (trigger-start services)
            report.flag(f"{row.get('Name')} ({row.get('DisplayName')}) is automatic but {row.get('State')}, "
                        f"exit code {code}")
        else:
            stopped.append(str(row.get("Name")))
    if stopped:
        report.fact(f"{len(stopped)} automatic services stopped without an error (often normal: delayed or "
                    f"trigger start): {', '.join(stopped[:15])}")
    if not rows:
        report.fact("every automatic service is running")


def windows_one(report: Report, name: str) -> None:
    result = commands.run_powershell(windows_script(name), timeout=40)
    if not report.command(result, f"service {name}", "Get-CimInstance Win32_Service"):
        return
    data = json.loads(result.stdout.strip() or "{}")
    service = data.get("service") if isinstance(data, dict) else None
    if not service:
        report.fact(f"no service called {name}")
        report.data["unit"] = {"State": "not-found"}
        return
    report.data["unit"] = service
    report.fact(f"{service.get('Name')} ({service.get('DisplayName')}): {service.get('State')}, start mode "
                f"{service.get('StartMode')}, exit code {service.get('ExitCode')}, pid {service.get('ProcessId')}")
    if service.get("PathName"):
        report.fact(f"program: {service['PathName']}")
    if service.get("StartMode") == "Auto" and service.get("State") != "Running":
        report.flag(f"{service.get('Name')} is automatic but {service.get('State')}")
    if service.get("ExitCode") not in (0, None, 1077):
        report.flag(f"{service.get('Name')} exit code {service.get('ExitCode')} (service-specific "
                    f"{service.get('ServiceSpecificExitCode')})")
    _recent_lines(report, logs.parse_winevent_json(json.dumps(
        [{**event, "provider": "Service Control Manager", "log": "System"} for event in data.get("events") or []])))


# --------------------------------------------------------------------------- #
# macOS (launchd)
# --------------------------------------------------------------------------- #

def parse_launchctl_list(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split(None, 2)
        if len(parts) == 3:
            pid, status, label = parts
            rows.append({"pid": None if pid == "-" else int(pid) if pid.isdigit() else None,
                         "status": int(status) if status.lstrip("-").isdigit() else 0, "label": label})
    return rows


def parse_launchctl_print(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        match = re.match(r"^\s{1,8}([a-z][a-z ]+?) = (.+)$", line)
        if match and match.group(1) not in values:
            values[match.group(1)] = match.group(2).strip()
    return values


def parse_print_disabled(text: str) -> dict[str, str]:
    """`launchctl print-disabled <domain>`: label -> enabled / disabled (older macOS: true = disabled)."""
    values = {}
    for match in re.finditer(r'^\s*"([^"]+)"\s*=>\s*(\w+)', text, re.M):
        values[match.group(1)] = {"true": "disabled", "false": "enabled"}.get(match.group(2), match.group(2))
    return values


def _macos_boot(report: Report, domain: str, name: str) -> str:
    """The boot state of a job: its override in print-disabled, else enabled (the default) (review 2026-10-29)."""
    result = commands.run(["launchctl", "print-disabled", domain], timeout=15)
    report.source(result.display)
    return parse_print_disabled(result.stdout).get(name, "enabled") if result.ok else "?"


def macos_failed(report: Report) -> None:
    result = commands.run(["launchctl", "list"], timeout=15)
    if not report.command(result, "launchd jobs", "launchctl"):
        return
    rows = parse_launchctl_list(result.stdout)
    failed = [row for row in rows if row["pid"] is None and row["status"] not in (0,)]
    report.data["failed"] = [row["label"] for row in failed]
    apple = [row for row in failed if row["label"].startswith("com.apple.")]
    for row in [row for row in failed if not row["label"].startswith("com.apple.")][:30]:
        report.flag(f"{row['label']} not running, last exit status {row['status']}")
    if apple:
        report.fact(f"{len(apple)} Apple jobs with a non-zero last exit (usually harmless): "
                    + ", ".join(row["label"] for row in apple[:8]))
    report.fact(f"{len(rows)} launchd jobs of this user session, {len(failed)} with a non-zero last exit")


def macos_one(report: Report, name: str) -> None:
    for domain in ("system", f"gui/{os.getuid() if hasattr(os, 'getuid') else 501}"):
        result = commands.run(["launchctl", "print", f"{domain}/{name}"], timeout=15)
        report.source(result.display)
        if result.ok:
            report.used("launchctl")
            values = parse_launchctl_print(result.stdout)
            values["boot"] = _macos_boot(report, domain, name)
            report.data["unit"] = values
            report.fact(f"{name} [{domain}]: state {values.get('state', '?')}, pid {values.get('pid', '-')}, "
                        f"last exit code {values.get('last exit code', '?')}, runs {values.get('runs', '?')}")
            if values.get("path"):
                report.fact(f"job file: {values['path']}")
            if values.get("last exit code") not in (None, "0", "(never exited)"):
                report.flag(f"{name}: last exit code {values.get('last exit code')}")
            log = commands.run(["log", "show", "--style", "ndjson", "--last", "1h", "--predicate",
                                f'process == "{name.rsplit(".", 1)[-1]}" OR subsystem == "{name}"'], timeout=60)
            if report.command(log, f"recent log of {name}", "log show"):
                _recent_lines(report, logs.parse_log_ndjson(log.stdout)[-LOG_LINES:])
            return
    report.fact(f"no launchd job called {name} (system or this user)")
    report.data["unit"] = {"state": "not-found"}


def collect(os_name: str, name: str = "") -> Report:
    report = Report("sys_services", os_name)
    name = (name or "").strip()
    if name and not valid_name(name):
        report.skip("service", f"'{name[:60]}' is not a valid service name")
        return report
    handlers = {"windows": (windows_one, windows_failed), "macos": (macos_one, macos_failed)}
    one, failed = handlers.get(os_name, (linux_one, linux_failed))
    if name:
        one(report, name)
    else:
        failed(report)
    return report


def state_of(report: Report, os_name: str) -> str:
    """The running state of the service of a sys_services report (re-checks): active / failed / inactive / ..."""
    unit = report.data.get("unit") or {}
    if os_name == "windows":
        return {"Running": "active", "Stopped": "inactive"}.get(str(unit.get("State")), str(unit.get("State", "?")))
    if os_name == "macos":
        return "active" if unit.get("state") == "running" else str(unit.get("state", "?"))
    return str(unit.get("ActiveState") or unit.get("LoadState") or "?")


def boot_state_of(report: Report, os_name: str) -> str:
    """enabled / disabled (start at boot) of the service of a report."""
    unit = report.data.get("unit") or {}
    if os_name == "windows":
        return {"Auto": "enabled", "Disabled": "disabled", "Manual": "manual"}.get(str(unit.get("StartMode")), "?")
    if os_name == "macos":
        return str(unit.get("boot") or ("disabled" if "disabled" in str(unit.get("state", "")) else "?"))
    return str(unit.get("UnitFileState") or "?")
