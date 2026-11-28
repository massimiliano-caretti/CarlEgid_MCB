"""Administrator accounts and the programs started at login."""

from __future__ import annotations

import json
import plistlib
import re
from pathlib import PurePosixPath

from engine.domains.computing.security.probe import INFO, RISK, WARNING, Finding, Probe

from engine.domains.computing.security.audit.ports import _json_list


# --------------------------------------------------------------------------- #
# Administrator accounts
# --------------------------------------------------------------------------- #

def parse_group_file(text: str, groups: tuple[str, ...] = ("sudo", "wheel", "admin")) -> dict[str, list[str]]:
    found = {}
    for line in (text or "").splitlines():
        parts = line.split(":")
        if len(parts) >= 4 and parts[0] in groups:
            found[parts[0]] = [m for m in parts[3].split(",") if m]
    return found


def uid_zero(passwd: str) -> list[str]:
    return [line.split(":")[0] for line in (passwd or "").splitlines()
            if len(line.split(":")) > 3 and line.split(":")[2] == "0"]


def check_admins(probe: Probe) -> list[Finding]:
    if probe.os_name == "windows":
        out = probe.powershell("Get-LocalGroupMember -SID S-1-5-32-544 | Select-Object Name,ObjectClass,"
                               "PrincipalSource | ConvertTo-Json -Compress")
        members = [str(m.get("Name")) for m in _json_list(out.out)]
        builtin = (_json_list(probe.powershell("Get-LocalUser | Where-Object { $_.SID -like '*-500' } | "
                                               "Select-Object Name,Enabled | ConvertTo-Json -Compress").out) or [{}])[0]
        source = "Get-LocalGroupMember -SID S-1-5-32-544 (Administrators)"
        findings = [_admin_count(members, source)]
        if builtin.get("Enabled") in (True, "True"):
            findings.append(Finding("admins", f"The built-in Administrator account ({builtin.get('Name')}) is "
                                              "enabled", WARNING, json.dumps(builtin), "Get-LocalUser",
                                    risk="a well-known account name for password guessing",
                                    fix=f"Disable-LocalUser -Name '{builtin.get('Name')}'",
                                    verify="Get-LocalUser: Enabled False"))
        return findings
    if probe.os_name == "macos":
        out = probe.run(["dscl", ".", "-read", "/Groups/admin", "GroupMembership"])
        members = out.out.split(":", 1)[1].split() if ":" in out.out else []
        return [_admin_count([m for m in members if m != "root"], "dscl . -read /Groups/admin GroupMembership")]
    groups = parse_group_file(probe.read("/etc/group") or "")
    members = sorted({m for values in groups.values() for m in values})
    findings = [_admin_count(members, "/etc/group (" + ", ".join(sorted(groups)) + ")" if groups else "/etc/group")]
    extra_root = [name for name in uid_zero(probe.read("/etc/passwd") or "") if name != "root"]
    if extra_root:
        findings.append(Finding("admins", "Accounts with user id 0 besides root: " + ", ".join(extra_root), RISK,
                                ", ".join(extra_root), "/etc/passwd",
                                risk="a second root account is a classic sign of a break-in",
                                fix="check who created it; lock it: sudo usermod -L <name>",
                                verify="awk -F: '$3==0' /etc/passwd shows only root"))
    return findings


def _admin_count(members: list[str], source: str) -> Finding:
    status = INFO if len(members) <= 2 else WARNING
    return Finding("admins", f"{len(members)} administrator accounts: {', '.join(members) or 'none found'}", status,
                   ", ".join(members), source,
                   risk="" if status == INFO else "every administrator account is a full key to the computer: "
                                                  "keep only the ones in use",
                   fix="" if status == INFO else "remove the administrator right from the accounts not in use")


# --------------------------------------------------------------------------- #
# Startup items
# --------------------------------------------------------------------------- #

SUSPICIOUS_PLACES = re.compile(r"(^|[\s\"'=])(/tmp/|/var/tmp/|/dev/shm/|~?/?[^\s\"']*/\.[^/\s\"']+/|"
                               r"[A-Za-z]:\\Users\\[^\\]+\\AppData\\Local\\Temp\\|\\Temp\\|/Users/Shared/)", re.I)


def suspicious_command(command: str) -> bool:
    """A program started from a temporary or hidden folder (where malware hides), or a downloaded script piped to a
    shell."""
    text = command or ""
    return bool(SUSPICIOUS_PLACES.search(text) or re.search(r"(curl|wget)[^|]*\|\s*(ba|z)?sh", text)
                or re.search(r"-enc(odedcommand)?\s+[A-Za-z0-9+/=]{20,}", text, re.I))


def parse_desktop_entry(text: str) -> dict:
    values = dict(re.findall(r"^\s*([A-Za-z-]+(?:\[[^\]]+\])?)\s*=\s*(.*)$", text or "", re.M))
    disabled = values.get("Hidden", "").lower() == "true" or values.get("X-GNOME-Autostart-enabled",
                                                                         "").lower() == "false"
    return {"name": values.get("Name", ""), "command": values.get("Exec", ""), "enabled": not disabled}


def check_startup(probe: Probe) -> list[Finding]:
    items: list[dict] = []
    if probe.os_name == "windows":
        out = probe.powershell("Get-CimInstance Win32_StartupCommand | Select-Object Name,Command,Location,User | "
                               "ConvertTo-Json -Compress")
        items = [{"name": str(i.get("Name")), "command": str(i.get("Command") or ""), "where": str(i.get("Location"))}
                 for i in _json_list(out.out)]
        source = "Get-CimInstance Win32_StartupCommand"
    elif probe.os_name == "macos":
        source = "LaunchAgents / LaunchDaemons"
        for folder in ("~/Library/LaunchAgents", "/Library/LaunchAgents", "/Library/LaunchDaemons"):
            for path in probe.glob(folder + "/*.plist"):
                text = probe.read(path)
                try:
                    data = plistlib.loads(text.encode("utf-8")) if text else {}
                except Exception:
                    data = {}
                command = " ".join(data.get("ProgramArguments") or []) or str(data.get("Program") or "")
                items.append({"name": PurePosixPath(path).name, "command": command, "where": folder})
    else:
        source = "XDG autostart, systemctl list-unit-files --state=enabled, crontab -l"
        for folder in ("~/.config/autostart", "/etc/xdg/autostart"):
            for path in probe.glob(folder + "/*.desktop"):
                entry = parse_desktop_entry(probe.read(path) or "")
                if entry["enabled"]:
                    items.append({"name": entry["name"] or PurePosixPath(path).name, "command": entry["command"],
                                  "where": folder})
        for scope in ([], ["--user"]):
            out = probe.run(["systemctl", *scope, "list-unit-files", "--type=service", "--state=enabled",
                             "--no-legend", "--no-pager"])
            for line in out.out.splitlines():
                if line.split():
                    items.append({"name": line.split()[0], "command": "",
                                  "where": "systemd " + ("user" if scope else "system")})
        cron = probe.run(["crontab", "-l"])
        for line in cron.out.splitlines():
            if line.strip() and not line.strip().startswith("#"):
                items.append({"name": "crontab", "command": line.strip(), "where": "user crontab"})
    findings = [Finding("startup", f"{len(items)} startup items", INFO,
                        "; ".join(f"{i['name']} ({i['where']})" for i in items[:40]), source,
                        extra={"items": items[:200]})]
    for item in items:
        if suspicious_command(item["command"]):
            findings.append(Finding("startup", f"Suspicious startup item: {item['name']}", RISK,
                                    f"{item['command'][:300]} ({item['where']})", source,
                                    risk="programs started from temporary / hidden folders or downloaded scripts are "
                                         "a typical sign of malware",
                                    fix="find out what it is before removing it; scan the file with sec_malware; "
                                        "then disable the startup item",
                                    verify="run the audit again: the item is gone"))
    return findings
