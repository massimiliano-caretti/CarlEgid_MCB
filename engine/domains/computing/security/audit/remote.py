"""Remote access: the SSH server's settings and other remote services."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Callable

from engine.domains.computing.security.probe import INFO, OK, RISK, WARNING, Finding, Probe

from engine.domains.computing.security.audit.ports import _json_list


# --------------------------------------------------------------------------- #
# SSH and remote desktop
# --------------------------------------------------------------------------- #

SSHD_DEFAULTS = {"permitrootlogin": "prohibit-password", "passwordauthentication": "yes",
                 "permitemptypasswords": "no", "port": "22", "x11forwarding": "no",
                 "pubkeyauthentication": "yes", "maxauthtries": "6"}


def parse_sshd_config(text: str, include: Callable[[str], list[str]] | None = None) -> dict[str, str]:
    """
    The effective global settings of sshd_config (lower-case keys): the FIRST value of a keyword wins, as in sshd;
    Include files are read in place (through `include(pattern) -> texts`); Match blocks are skipped.
    """
    values: dict[str, str] = {}

    def walk(content: str, depth: int) -> None:
        in_match = False
        for raw in (content or "").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            parts = re.split(r"\s+|\s*=\s*", line, maxsplit=1)
            key = parts[0].lower()
            value = parts[1].strip() if len(parts) > 1 else ""
            if key == "match":
                in_match = True
                continue
            if in_match:
                continue
            if key == "include" and include and depth < 4:
                for pattern in value.split():
                    for text in include(pattern):
                        walk(text, depth + 1)
                continue
            values.setdefault(key, value)

    walk(text, 0)
    return values


def sshd_findings(settings: dict[str, str], source: str, running: bool | None) -> list[Finding]:
    effective = {**SSHD_DEFAULTS, **settings}
    state = "running" if running else "not running" if running is False else "state unknown"
    findings = [Finding("remote", f"SSH server: {state}, port {effective['port']}", INFO,
                        ", ".join(f"{k}={effective[k]}" for k in ("permitrootlogin", "passwordauthentication",
                                                                   "permitemptypasswords", "port")), source)]
    if running is False:
        return findings
    verify = "sudo sshd -T | grep -Ei 'permitrootlogin|passwordauthentication|permitemptypasswords'"
    if effective["permitemptypasswords"].lower() == "yes":
        findings.append(Finding("remote", "SSH accepts accounts with an EMPTY password", RISK,
                                "PermitEmptyPasswords yes", source, risk="anyone can log in to such an account",
                                fix="PermitEmptyPasswords no in sshd_config, then restart sshd", verify=verify))
    if effective["permitrootlogin"].lower() == "yes":
        findings.append(Finding("remote", "SSH allows root login with a password", RISK, "PermitRootLogin yes",
                                source, risk="password guessing goes straight to the administrator account",
                                fix="PermitRootLogin no in sshd_config, then restart sshd", verify=verify))
    if effective["passwordauthentication"].lower() == "yes":
        findings.append(Finding("remote", "SSH accepts password logins", WARNING,
                                "PasswordAuthentication " + ("yes (default)" if "passwordauthentication"
                                                             not in settings else "yes"), source,
                                risk="passwords can be guessed from the network; keys are much safer",
                                fix="copy your key (ssh-copy-id user@host), then PasswordAuthentication no in "
                                    "sshd_config and restart sshd",
                                verify=verify))
    return findings


def check_remote(probe: Probe) -> list[Finding]:
    if probe.os_name == "windows":
        script = ("$t=Get-ItemProperty 'HKLM:\\System\\CurrentControlSet\\Control\\Terminal Server' "
                  "-ErrorAction SilentlyContinue; $n=Get-ItemProperty 'HKLM:\\System\\CurrentControlSet\\Control"
                  "\\Terminal Server\\WinStations\\RDP-Tcp' -ErrorAction SilentlyContinue; "
                  "$s=Get-Service sshd -ErrorAction SilentlyContinue; [pscustomobject]@{fDenyTSConnections="
                  "$t.fDenyTSConnections;UserAuthentication=$n.UserAuthentication;sshd=[string]$s.Status} | "
                  "ConvertTo-Json -Compress")
        data = (_json_list(probe.powershell(script).out) or [{}])[0]
        source = "registry Terminal Server (RDP), Get-Service sshd"
        findings = []
        rdp_on = data.get("fDenyTSConnections") in (0, "0")
        if rdp_on and data.get("UserAuthentication") in (0, "0"):
            findings.append(Finding("remote", "Remote Desktop is on WITHOUT Network Level Authentication", RISK,
                                    json.dumps(data), source,
                                    risk="the login screen is exposed to the network before any authentication",
                                    fix="System Properties > Remote > 'Allow connections only from computers running "
                                        "Remote Desktop with Network Level Authentication', or turn Remote Desktop "
                                        "off",
                                    verify="(Get-ItemProperty '...\\WinStations\\RDP-Tcp').UserAuthentication = 1"))
        elif rdp_on:
            findings.append(Finding("remote", "Remote Desktop is on (with Network Level Authentication)", WARNING,
                                    json.dumps(data), source,
                                    risk="keep it only if you use it; never forward port 3389 on the router",
                                    fix="Settings > System > Remote Desktop: off when not used"))
        else:
            findings.append(Finding("remote", "Remote Desktop is off", OK, json.dumps(data), source))
        if data.get("sshd") == "Running":
            config = probe.read("C:/ProgramData/ssh/sshd_config") or ""
            findings += sshd_findings(parse_sshd_config(config), "C:/ProgramData/ssh/sshd_config", True)
        return findings
    paths = ["/etc/ssh/sshd_config"]
    text = probe.read(paths[0])
    running = None
    if probe.os_name == "linux":
        for unit in ("ssh", "sshd"):
            out = probe.run(["systemctl", "is-active", unit])
            if out.out.strip() == "active":
                running = True
                break
            if out.out.strip() in ("inactive", "failed"):
                running = False
    else:
        running = probe.run(["launchctl", "print", "system/com.openssh.sshd"]).ok
    findings: list[Finding] = []
    if text is None and running is not True:
        findings.append(Finding("remote", "No SSH server configured", OK, "no /etc/ssh/sshd_config", paths[0]))
    else:
        def include(pattern: str) -> list[str]:
            full = pattern if pattern.startswith("/") else str(PurePosixPath("/etc/ssh") / pattern)
            return [probe.read(p) or "" for p in probe.glob(full)]
        findings += sshd_findings(parse_sshd_config(text or "", include), paths[0], running)
    if probe.os_name == "macos":
        if probe.run(["launchctl", "print", "system/com.apple.screensharing"]).ok:
            findings.append(Finding("remote", "Screen Sharing (VNC) is on", WARNING,
                                    "launchctl print system/com.apple.screensharing: loaded", "launchctl",
                                    risk="remote control of the screen from the network",
                                    fix="System Settings > General > Sharing > Screen Sharing: off when not used"))
    return findings
