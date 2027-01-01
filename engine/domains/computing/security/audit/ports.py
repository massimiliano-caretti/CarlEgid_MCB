"""Listening ports per operating system and their findings."""

from __future__ import annotations

import json
import re

from engine.domains.computing.security.probe import INFO, OK, RISK, UNKNOWN, WARNING, Finding, Probe


# Services that should not be open to the whole network of a home computer (port -> name, why)
RISKY_PORTS = {
    21: ("FTP", "passwords travel in clear text"),
    23: ("Telnet", "passwords travel in clear text"),
    135: ("Windows RPC", "a frequent target of network worms"),
    139: ("NetBIOS / SMB", "file sharing open to the network"),
    445: ("SMB", "file sharing open to the network, a frequent ransomware entry point"),
    3389: ("Remote Desktop (RDP)", "remote control of the computer, a frequent target of password attacks"),
    5900: ("VNC", "remote control of the screen, often with weak passwords"),
    3306: ("MySQL / MariaDB", "a database reachable from the network"),
    5432: ("PostgreSQL", "a database reachable from the network"),
    6379: ("Redis", "a database usually without a password"),
    27017: ("MongoDB", "a database often without a password"),
    9200: ("Elasticsearch", "a search database often without a password"),
    11434: ("Ollama", "the local model server answers anyone on the network"),
    2375: ("Docker API", "full control of the computer through Docker without a password"),
}
NOTED_PORTS = {22: "SSH", 80: "HTTP", 443: "HTTPS", 631: "printing (CUPS)", 5353: "mDNS (local name discovery)",
               53: "DNS", 8080: "HTTP (alternative)", 1900: "UPnP / SSDP"}
ALL_INTERFACES = {"0.0.0.0", "::", "*", "[::]", ""}


def _is_loopback(address: str) -> bool:
    address = address.split("%")[0].strip("[]")
    return address.startswith("127.") or address in ("::1", "localhost") or address.startswith("::ffff:127.")


def _split_address(text: str) -> tuple[str, int | None]:
    """'0.0.0.0:22' / '[::]:22' / '*:22' / '127.0.0.53%lo:53' / '*.22' -> (address, port)."""
    text = text.strip()
    match = re.match(r"^(.*)[:.](\d+|\*)$", text)
    if not match:
        return text, None
    address, port = match.group(1), match.group(2)
    return address.split("%")[0].strip("[]"), (int(port) if port.isdigit() else None)


# --------------------------------------------------------------------------- #
# Ports
# --------------------------------------------------------------------------- #

def parse_ss(text: str) -> list[dict]:
    """`ss -tulpnH` (Linux): Netid State Recv-Q Send-Q Local Peer [Process]."""
    rows = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] not in ("tcp", "udp"):
            continue
        if parts[0] == "tcp" and parts[1] != "LISTEN":
            continue
        address, port = _split_address(parts[4])
        process = " ".join(parts[6:]) if len(parts) > 6 else ""
        name = re.search(r'\(\("([^"]+)",pid=(\d+)', process)
        rows.append({"proto": parts[0], "address": address, "port": port,
                     "process": name.group(1) if name else "", "pid": int(name.group(2)) if name else None})
    return rows


def parse_lsof(text: str, proto: str) -> list[dict]:
    """`lsof -nP -iTCP -sTCP:LISTEN` / `lsof -nP -iUDP` (macOS): COMMAND PID USER FD TYPE DEVICE SIZE NODE NAME."""
    rows = []
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 9 or not parts[1].isdigit():
            continue
        name = parts[8] if parts[-1].startswith("(") else parts[-1]
        if "->" in name:                         # a connection, not a listener
            continue
        address, port = _split_address(name)
        rows.append({"proto": proto, "address": address, "port": port, "process": parts[0].replace("\\x20", " "),
                     "pid": int(parts[1])})
    return rows


def parse_windows_ports(text: str) -> list[dict]:
    """The JSON of the PowerShell listing (WINDOWS_PORTS)."""
    rows = []
    for item in _json_list(text):
        try:
            port = int(item.get("port"))
        except (TypeError, ValueError):
            continue
        rows.append({"proto": str(item.get("proto") or "tcp"), "address": str(item.get("address") or ""),
                     "port": port, "process": str(item.get("process") or ""), "pid": item.get("pid")})
    return rows


WINDOWS_PORTS = (
    "$r=@(); Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $r += "
    "[pscustomobject]@{proto='tcp';address=$_.LocalAddress;port=$_.LocalPort;pid=$_.OwningProcess;"
    "process=(Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName} }; "
    "Get-NetUDPEndpoint -ErrorAction SilentlyContinue | ForEach-Object { $r += "
    "[pscustomobject]@{proto='udp';address=$_.LocalAddress;port=$_.LocalPort;pid=$_.OwningProcess;"
    "process=(Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName} }; "
    "$r | ConvertTo-Json -Compress")


def _json_list(text: str) -> list[dict]:
    try:
        data = json.loads((text or "").strip() or "[]")
    except ValueError:
        return []
    data = data if isinstance(data, list) else [data]
    return [item for item in data if isinstance(item, dict)]


def listening_ports(probe: Probe) -> tuple[list[dict], str, str]:
    """(rows, source command, problem)."""
    if probe.os_name == "windows":
        out = probe.powershell(WINDOWS_PORTS)
        return parse_windows_ports(out.out), "PowerShell Get-NetTCPConnection / Get-NetUDPEndpoint", (
            "" if out.ok else out.err.strip()[:200])
    if probe.os_name == "macos":
        tcp = probe.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"])
        udp = probe.run(["lsof", "-nP", "-iUDP"])
        rows = parse_lsof(tcp.out, "tcp") + parse_lsof(udp.out, "udp")
        return rows, "lsof -nP -iTCP -sTCP:LISTEN; lsof -nP -iUDP", ("" if tcp.ok or rows else tcp.err.strip()[:200])
    out = probe.run(["ss", "-tulpnH"])
    if out.missing:
        out = probe.run(["netstat", "-tulpn"])
        return parse_netstat(out.out), "netstat -tulpn", ("" if out.ok else out.err.strip()[:200])
    return parse_ss(out.out), "ss -tulpnH", ("" if out.ok else out.err.strip()[:200])


def parse_netstat(text: str) -> list[dict]:
    """`netstat -tulpn` (older Linux): Proto Recv-Q Send-Q Local Foreign [State] PID/Program."""
    rows = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 6 or not parts[0].startswith(("tcp", "udp")):
            continue
        if parts[0].startswith("tcp") and "LISTEN" not in parts:
            continue
        address, port = _split_address(parts[3])
        owner = parts[-1] if "/" in parts[-1] else ""
        pid, _, name = owner.partition("/")
        rows.append({"proto": parts[0][:3], "address": address, "port": port, "process": name,
                     "pid": int(pid) if pid.isdigit() else None})
    return rows


EPHEMERAL_UDP = 32768          # UDP sockets above it are the client side of a conversation (browsers, sync apps)
INFO_PORTS = {5353, 1900, 67, 68, 546, 547, 5355}


def _multicast(address: str) -> bool:
    return address.startswith(("224.", "239.", "ff0", "ff1"))


def check_ports(probe: Probe) -> list[Finding]:
    rows, source, problem = listening_ports(probe)
    if not rows:
        return [Finding("ports", "Listening ports could not be read", UNKNOWN, problem, source,
                        fix="Run the audit again as administrator, or check the command by hand: " + source)]
    findings, seen, local = [], set(), []
    unknown_process = 0
    for row in rows:
        port = row["port"]
        key = (row["proto"], port, row["address"] in ALL_INTERFACES or not _is_loopback(row["address"]))
        if key in seen or port is None:
            continue
        seen.add(key)
        exposed = key[2]
        if row["proto"] == "udp" and port >= EPHEMERAL_UDP and port not in RISKY_PORTS:
            continue                                     # the client side of a conversation, not a service
        process = row["process"] or "unknown process"
        evidence = f"{row['proto']} {row['address'] or '*'}:{port} — {process}" + (
            f" (pid {row['pid']})" if row.get("pid") else "")
        if not exposed:
            local.append(f"{port}/{row['proto']} {process}")
            continue
        if not row["process"]:
            unknown_process += 1
        extra = {"port": port, "proto": row["proto"], "process": process}
        verify = f"Run the audit again: port {port} must be closed or bound to 127.0.0.1"
        if port in RISKY_PORTS and (row["proto"] == "tcp" or port in (137, 138, 139, 445)):
            name, why = RISKY_PORTS[port]
            findings.append(Finding("ports", f"{name} on port {port} is open to the network", RISK, evidence, source,
                                    risk=why, fix=_port_fix(probe.os_name, port, row["proto"], process),
                                    verify=verify, extra=extra))
            continue
        label = NOTED_PORTS.get(port, "")
        quiet = port in INFO_PORTS or _multicast(row["address"])
        findings.append(Finding(
            "ports", f"Port {port}/{row['proto']}{' (' + label + ')' if label else ''} is open to the network",
            INFO if quiet else WARNING, evidence, source,
            risk="" if quiet else "any device of the network can reach this service: keep it only if you use it "
                                  "from other devices",
            fix="" if quiet else _port_fix(probe.os_name, port, row["proto"], process),
            verify="" if quiet else verify, extra=extra))
    if local:
        findings.append(Finding("ports", f"{len(local)} ports listen on this computer only (loopback)", OK,
                                "; ".join(local[:40]), source))
    if unknown_process:
        findings.append(Finding("ports", f"{unknown_process} network ports without the name of their process",
                                UNKNOWN, "sockets of other users are hidden without administrator rights", source,
                                fix=("sudo ss -tulpn" if probe.os_name == "linux" else
                                     "sudo lsof -nP -iTCP -sTCP:LISTEN" if probe.os_name == "macos" else
                                     "PowerShell as administrator: Get-NetTCPConnection -State Listen")))
    return findings


def _port_fix(os_name: str, port: int, proto: str, process: str) -> str:
    stop = f"stop or uninstall the service behind it ({process}) if you do not use it, or bind it to 127.0.0.1"
    if os_name == "windows":
        return (f"{stop}; or block it: New-NetFirewallRule -DisplayName 'Block {port}' -Direction Inbound "
                f"-Protocol {proto.upper()} -LocalPort {port} -Action Block (administrator PowerShell)")
    if os_name == "macos":
        return f"{stop}; or turn on the application firewall: System Settings > Network > Firewall"
    return f"{stop}; or block it in the firewall: sudo ufw deny {port}/{proto}"
