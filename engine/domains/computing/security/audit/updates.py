"""Automatic updates per operating system."""

from __future__ import annotations

import json
import re

from engine.domains.computing.security.probe import OK, RISK, UNKNOWN, WARNING, Finding, Probe

from engine.domains.computing.security.audit.ports import _json_list


# --------------------------------------------------------------------------- #
# Automatic updates
# --------------------------------------------------------------------------- #

def parse_apt_periodic(text: str) -> dict[str, str]:
    return {key: value for key, value in re.findall(r'APT::Periodic::([\w-]+)\s+"([^"]*)"', text or "")}


def check_updates(probe: Probe) -> list[Finding]:
    if probe.os_name == "windows":
        script = ("$p=Get-ItemProperty 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate\\AU' "
                  "-ErrorAction SilentlyContinue; $s=Get-Service wuauserv -ErrorAction SilentlyContinue; "
                  "[pscustomobject]@{NoAutoUpdate=$p.NoAutoUpdate;AUOptions=$p.AUOptions;"
                  "StartType=[string]$s.StartType} | ConvertTo-Json -Compress")
        data = (_json_list(probe.powershell(script).out) or [{}])[0]
        source = "registry WindowsUpdate\\AU policy; Get-Service wuauserv"
        if str(data.get("StartType")) == "Disabled" or data.get("NoAutoUpdate") in (1, "1"):
            return [Finding("updates", "Automatic Windows updates are turned off", RISK, json.dumps(data), source,
                            risk="security fixes do not arrive",
                            fix="Set-Service wuauserv -StartupType Manual; remove the NoAutoUpdate policy "
                                "(gpedit: Configure Automatic Updates = Not configured)",
                            verify="Settings > Windows Update shows the last check and no paused updates")]
        return [Finding("updates", "Windows Update is on (no policy turns it off)", OK, json.dumps(data), source)]
    if probe.os_name == "macos":
        values = {}
        for key in ("AutomaticCheckEnabled", "AutomaticDownload", "CriticalUpdateInstall"):
            out = probe.run(["defaults", "read", "/Library/Preferences/com.apple.SoftwareUpdate", key])
            values[key] = out.out.strip() if out.ok else "default"
        source = "defaults read /Library/Preferences/com.apple.SoftwareUpdate"
        off = [key for key, value in values.items() if value == "0"]
        if off:
            return [Finding("updates", "Automatic macOS updates are partly off: " + ", ".join(off), RISK,
                            json.dumps(values), source, risk="security fixes do not arrive by themselves",
                            fix="System Settings > General > Software Update > Automatic updates: turn on "
                                "'Install Security Responses and system files'",
                            verify=source + " CriticalUpdateInstall -> 1")]
        return [Finding("updates", "Automatic macOS security updates are on", OK, json.dumps(values), source)]
    findings = []
    periodic = {}
    for path in probe.glob("/etc/apt/apt.conf.d/*"):
        periodic.update(parse_apt_periodic(probe.read(path) or ""))
    if probe.exists("/usr/bin/apt-get") or periodic:
        installed = probe.exists("/usr/bin/unattended-upgrade")
        on = periodic.get("Unattended-Upgrade", "0") not in ("0", "")
        source = "/etc/apt/apt.conf.d (APT::Periodic), unattended-upgrades"
        if installed and on:
            findings.append(Finding("updates", "Automatic security updates are on (unattended-upgrades)", OK,
                                    json.dumps(periodic), source))
        else:
            findings.append(Finding(
                "updates", "Automatic security updates are off", RISK if not installed else WARNING,
                json.dumps(periodic) + ("" if installed else "; unattended-upgrades not installed"), source,
                risk="security fixes wait until someone updates by hand",
                fix="sudo apt install unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades",
                verify='grep Unattended-Upgrade /etc/apt/apt.conf.d/20auto-upgrades: "1"'))
        return findings
    for timer in ("dnf-automatic.timer", "dnf5-automatic.timer", "dnf-automatic-install.timer"):
        out = probe.run(["systemctl", "is-enabled", timer])
        if out.out.strip() == "enabled":
            return [Finding("updates", f"Automatic updates are on ({timer})", OK, out.out.strip(),
                            "systemctl is-enabled " + timer)]
    if probe.exists("/usr/bin/dnf"):
        return [Finding("updates", "Automatic updates are off (dnf-automatic not enabled)", WARNING, "",
                        "systemctl is-enabled dnf-automatic.timer",
                        risk="security fixes wait until someone updates by hand",
                        fix="sudo dnf install dnf-automatic && sudo systemctl enable --now dnf-automatic.timer",
                        verify="systemctl is-enabled dnf-automatic.timer: enabled")]
    return [Finding("updates", "Automatic updates: package manager not recognised", UNKNOWN, "", "apt / dnf",
                    fix="check the update settings of your distribution")]
