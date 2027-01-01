"""The firewall state per operating system."""

from __future__ import annotations

import re

from engine.domains.computing.security.probe import INFO, OK, RISK, UNKNOWN, WARNING, Finding, Probe

from engine.domains.computing.security.audit.ports import _json_list


# --------------------------------------------------------------------------- #
# Firewall
# --------------------------------------------------------------------------- #

def parse_ufw_conf(text: str) -> bool | None:
    match = re.search(r"^\s*ENABLED\s*=\s*(\w+)", text or "", re.M)
    return None if not match else match.group(1).lower() == "yes"


def parse_ufw_status(text: str) -> dict:
    """`ufw status verbose`: {"active": bool, "incoming": "deny", "rules": [...]} ({} when not readable)."""
    match = re.search(r"^Status:\s*(\w+)", text or "", re.M)
    if not match:
        return {}
    default = re.search(r"^Default:\s*(\w+)\s*\(incoming\)", text, re.M)
    rules = [line.strip() for line in text.splitlines() if re.search(r"\b(ALLOW|DENY|REJECT|LIMIT)\b", line)]
    return {"active": match.group(1).lower() == "active", "incoming": default.group(1) if default else "",
            "rules": rules}


def parse_firewall_profiles(text: str) -> dict[str, bool]:
    """Windows Get-NetFirewallProfile | Select Name,Enabled | ConvertTo-Json."""
    profiles = {}
    for item in _json_list(text):
        enabled = item.get("Enabled")
        profiles[str(item.get("Name") or "?")] = enabled in (True, 1, "True", "true")
    return profiles


def parse_socketfilterfw(text: str) -> bool | None:
    """macOS socketfilterfw --getglobalstate: 'Firewall is enabled. (State = 1)'."""
    match = re.search(r"State\s*=\s*(\d)", text or "")
    if match:
        return match.group(1) != "0"
    lowered = (text or "").lower()
    return True if "enabled" in lowered else False if "disabled" in lowered else None


def parse_stealth(text: str) -> bool | None:
    """macOS socketfilterfw --getstealthmode: 'Firewall stealth mode is on' / 'Stealth mode disabled'."""
    lowered = (text or "").lower()
    if re.search(r"\b(on|enabled)\b", lowered):
        return True
    return False if re.search(r"\b(off|disabled)\b", lowered) else None


def check_firewall(probe: Probe) -> list[Finding]:
    if probe.os_name == "windows":
        out = probe.powershell("Get-NetFirewallProfile | Select-Object Name,Enabled | ConvertTo-Json -Compress")
        profiles = parse_firewall_profiles(out.out)
        source = "PowerShell Get-NetFirewallProfile (Windows Defender Firewall)"
        if not profiles:
            return [Finding("firewall", "Firewall state not readable", UNKNOWN, out.err[:200], source)]
        off = [name for name, enabled in profiles.items() if not enabled]
        evidence = ", ".join(f"{name}: {'on' if on else 'OFF'}" for name, on in profiles.items())
        if off:
            return [Finding("firewall", f"Windows Defender Firewall is OFF for: {', '.join(off)}", RISK, evidence,
                            source, risk="every service of the computer is reachable from the network",
                            fix="Set-NetFirewallProfile -Profile " + ",".join(off) + " -Enabled True (administrator "
                                "PowerShell)",
                            verify="Get-NetFirewallProfile | Select Name,Enabled: every profile True")]
        return [Finding("firewall", "Windows Defender Firewall is on for every profile", OK, evidence, source)]
    if probe.os_name == "macos":
        tool = "/usr/libexec/ApplicationFirewall/socketfilterfw"
        out = probe.run([tool, "--getglobalstate"])
        state = parse_socketfilterfw(out.text)
        stealth = parse_stealth(probe.run([tool, "--getstealthmode"]).text)
        source = "socketfilterfw --getglobalstate (macOS application firewall)"
        if state is None:
            return [Finding("firewall", "Firewall state not readable", UNKNOWN, out.text[:200], source)]
        if not state:
            return [Finding("firewall", "The macOS application firewall is OFF", WARNING, out.text.strip()[:200],
                            source, risk="services you share (files, screen) are reachable by every device of the "
                            "network",
                            fix=f"sudo {tool} --setglobalstate on   (or System Settings > Network > Firewall)",
                            verify=f"{tool} --getglobalstate: 'Firewall is enabled'")]
        findings = [Finding("firewall", "The macOS application firewall is on", OK, out.text.strip()[:200], source)]
        if stealth is False:
            findings.append(Finding("firewall", "Stealth mode is off", INFO, "socketfilterfw --getstealthmode",
                                    source, risk="the computer answers pings and probes from the network",
                                    fix=f"sudo {tool} --setstealthmode on",
                                    verify=f"{tool} --getstealthmode"))
        return findings
    return _linux_firewall(probe)


def _linux_firewall(probe: Probe) -> list[Finding]:
    found: list[Finding] = []
    conf = probe.read("/etc/ufw/ufw.conf")
    status = probe.run(["ufw", "status", "verbose"])
    parsed = parse_ufw_status(status.out)
    if parsed:
        source = "ufw status verbose"
        if parsed["active"]:
            level = OK if parsed["incoming"].lower() in ("deny", "reject") else WARNING
            found.append(Finding("firewall", f"ufw is active (incoming: {parsed['incoming'] or '?'}, "
                                             f"{len(parsed['rules'])} rules)", level,
                                 "\n".join(parsed["rules"][:15]), source,
                                 risk="" if level == OK else "incoming connections are allowed by default",
                                 fix="" if level == OK else "sudo ufw default deny incoming",
                                 verify="" if level == OK else "sudo ufw status verbose: 'deny (incoming)'"))
            return found
    enabled = parse_ufw_conf(conf) if conf is not None else None
    if enabled:
        found.append(Finding("firewall", "ufw is enabled (rules readable only as administrator)", OK,
                             "ENABLED=yes in /etc/ufw/ufw.conf", "/etc/ufw/ufw.conf",
                             fix="", verify="sudo ufw status verbose"))
        return found
    firewalld = probe.run(["firewall-cmd", "--state"])
    if firewalld.out.strip() == "running":
        return [Finding("firewall", "firewalld is running", OK, "firewall-cmd --state: running", "firewall-cmd")]
    nft = probe.run(["nft", "list", "ruleset"])
    if nft.ok and re.search(r"hook\s+input", nft.out):
        policy = re.search(r"hook\s+input[^;]*;\s*policy\s+(\w+)", nft.out)
        level = OK if policy and policy.group(1) == "drop" else WARNING
        return [Finding("firewall", f"nftables has an input chain (policy {policy.group(1) if policy else '?'})",
                        level, nft.out[:600], "nft list ruleset",
                        risk="" if level == OK else "the input chain accepts by default",
                        fix="" if level == OK else "set 'policy drop' on the input chain, or use ufw: "
                                                   "sudo ufw enable")]
    if enabled is False or (parsed and not parsed["active"]):
        return [Finding("firewall", "No active firewall (ufw is installed but disabled)", RISK,
                        "ENABLED=no in /etc/ufw/ufw.conf" if enabled is False else status.out.strip()[:200],
                        "/etc/ufw/ufw.conf; ufw status",
                        risk="every listening service is reachable from the network",
                        fix="sudo ufw default deny incoming && sudo ufw allow ssh (only if you use SSH) && "
                            "sudo ufw enable",
                        verify="sudo ufw status verbose: 'Status: active'")]
    if conf is None and firewalld.missing and (nft.missing or not nft.ok):
        return [Finding("firewall", "No firewall found, or its rules need administrator rights", UNKNOWN,
                        (nft.err or status.err).strip()[:200], "ufw / firewall-cmd / nft",
                        fix="sudo nft list ruleset   (or install ufw: sudo apt install ufw)",
                        verify="sudo ufw status verbose")]
    return [Finding("firewall", "No active firewall rules found", WARNING, (nft.out or nft.err).strip()[:300],
                    "nft list ruleset", risk="every listening service may be reachable from the network",
                    fix="sudo ufw default deny incoming && sudo ufw enable", verify="sudo ufw status verbose")]
