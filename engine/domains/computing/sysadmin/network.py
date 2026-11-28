"""
sys_network: interfaces and addresses, routes and the default gateway, DNS servers, gateway reachability, a name
lookup, listening ports with their process, the Wi-Fi signal — and, when the user names one, a target host / port.

  Linux    ip -j addr / ip -j route, resolvectl (or /etc/resolv.conf), nmcli, ss -tulpn, ping
  Windows  Get-NetIPConfiguration, Get-NetTCPConnection / Get-NetUDPEndpoint, netsh wlan, ping
  macOS    ifconfig, netstat -rn, scutil --dns, lsof -iTCP -sTCP:LISTEN, ping

The only network traffic: two pings to the gateway, one name lookup (through the configured DNS servers), and the
target the user names (a ping and, with a port, one TCP connection). Nothing else leaves the computer.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import threading
from typing import Any

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.report import Report

HOST_PATTERN = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9\-]{0,62}[A-Za-z0-9])?"
                          r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,62}[A-Za-z0-9])?)*\.?$")
DEFAULT_LOOKUP = "example.com"          # IANA's reserved name: only the DNS servers are asked
LOOKUP_TIMEOUT_S = 5.0
CONNECT_TIMEOUT_S = 5.0
WIFI_WEAK = 35                          # % signal


def valid_host(text: str) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return bool(HOST_PATTERN.match(text))


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def parse_ip_addr(text: str) -> list[dict[str, Any]]:
    interfaces = []
    for row in json.loads(text or "[]"):
        addresses = [f"{a.get('local')}/{a.get('prefixlen')}" for a in row.get("addr_info", []) if a.get("local")]
        interfaces.append({"name": row.get("ifname"), "state": row.get("operstate", "?"),
                           "addresses": addresses, "loopback": "LOOPBACK" in (row.get("flags") or [])})
    return interfaces


def parse_ip_route(text: str) -> list[dict[str, Any]]:
    return [{"gateway": row.get("gateway"), "device": row.get("dev"), "metric": row.get("metric", 0)}
            for row in json.loads(text or "[]") if row.get("dst") == "default" and row.get("gateway")]


def parse_resolvectl(text: str) -> list[str]:
    servers: list[str] = []
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() in ("DNS Servers", "Current DNS Server"):
            for server in value.split():
                if server not in servers:
                    servers.append(server)
    return servers


def parse_resolv_conf(text: str) -> list[str]:
    return [line.split()[1] for line in text.splitlines() if line.startswith("nameserver") and len(line.split()) > 1]


def parse_ping(text: str) -> dict[str, Any]:
    """Loss % and average round trip (ms) of ping on Linux, macOS and Windows."""
    loss = re.search(r"(\d+(?:\.\d+)?)% (?:packet )?loss", text)
    avg = (re.search(r"= [\d.]+/([\d.]+)/", text)                  # rtt min/avg/max (Linux, macOS)
           or re.search(r"Average = (\d+)ms", text))               # Windows
    return {"loss": float(loss.group(1)) if loss else None, "avg_ms": float(avg.group(1)) if avg else None}


def parse_ss(text: str) -> list[dict[str, Any]]:
    """`ss -H -tulpn`: protocol, local address, port, processes."""
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        local = parts[4]
        address, _, port = local.rpartition(":")
        processes = re.findall(r'\("([^"]+)",pid=(\d+)', line)
        rows.append({"proto": parts[0], "address": address.strip("[]").split("%")[0], "port": port,
                     "process": ", ".join(f"{name} (pid {pid})" for name, pid in processes) or "?"})
    return rows


def parse_nmcli_wifi(text: str) -> dict[str, Any] | None:
    """`nmcli -t -f IN-USE,SSID,SIGNAL,SECURITY device wifi list --rescan no`: the network in use."""
    for line in text.splitlines():
        fields = re.split(r"(?<!\\):", line)
        if len(fields) >= 3 and fields[0] == "*":
            return {"ssid": fields[1].replace("\\:", ":"), "signal": int(fields[2]) if fields[2].isdigit() else None,
                    "security": fields[3] if len(fields) > 3 else ""}
    return None


def parse_nmcli_devices(text: str) -> list[dict[str, str]]:
    rows = []
    for line in text.splitlines():
        fields = re.split(r"(?<!\\):", line)
        if len(fields) >= 3:
            rows.append({"device": fields[0], "type": fields[1], "state": fields[2],
                         "connection": fields[3] if len(fields) > 3 else ""})
    return rows


def parse_ifconfig(text: str) -> list[dict[str, Any]]:
    interfaces, current = [], None
    for line in text.splitlines():
        header = re.match(r"^([A-Za-z0-9]+): flags=\S+<([^>]*)>", line)
        if header:
            current = {"name": header.group(1), "state": "up" if "UP" in header.group(2).split(",") else "down",
                       "addresses": [], "loopback": "LOOPBACK" in header.group(2)}
            interfaces.append(current)
            continue
        if current is None:
            continue
        address = re.match(r"^\s+inet6? ([0-9a-f.:%]+)", line)
        if address:
            current["addresses"].append(address.group(1).split("%")[0])
        status = re.match(r"^\s+status: (\w+)", line)
        if status:
            current["state"] = status.group(1)
    return interfaces


def parse_netstat_default(text: str) -> list[dict[str, Any]]:
    routes = []
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "default" and len(parts) >= 2 and valid_host(parts[1]):
            routes.append({"gateway": parts[1], "device": parts[-1], "metric": 0})
    return routes


def parse_scutil_dns(text: str) -> list[str]:
    servers: list[str] = []
    for match in re.finditer(r"nameserver\[\d+\] : (\S+)", text):
        if match.group(1) not in servers:
            servers.append(match.group(1))
    return servers


def parse_lsof_listen(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 9:
            address, _, port = parts[8].rpartition(":")
            rows.append({"proto": parts[7].lower(), "address": address, "port": port,
                         "process": f"{parts[0]} (pid {parts[1]})"})
    return rows


# --------------------------------------------------------------------------- #
# Probes (the only traffic)
# --------------------------------------------------------------------------- #

def lookup(name: str, timeout: float = LOOKUP_TIMEOUT_S) -> tuple[list[str], str]:
    """(addresses, error) of a name through the system resolver, within `timeout`."""
    found: dict[str, Any] = {}

    def resolve() -> None:
        try:
            found["addresses"] = sorted({info[4][0] for info in socket.getaddrinfo(name, None)})
        except OSError as exc:
            found["error"] = str(exc)

    worker = threading.Thread(target=resolve, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        return [], f"no answer within {timeout:g} s"
    return found.get("addresses", []), found.get("error", "")


def connect(host: str, port: int, timeout: float = CONNECT_TIMEOUT_S) -> str:
    """"" when a TCP connection to host:port opens (closed at once), else the error."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return ""
    except OSError as exc:
        return str(exc) or type(exc).__name__


def ping_argv(os_name: str, host: str) -> list[str]:
    if os_name == "windows":
        return ["ping", "-n", "2", "-w", "2000", host]
    if os_name == "macos":
        return ["ping", "-c", "2", "-t", "4", host]
    return ["ping", "-c", "2", "-W", "2", host]


def _ping(report: Report, os_name: str, host: str, label: str) -> dict[str, Any]:
    result = commands.run(ping_argv(os_name, host), timeout=15)
    report.source(result.display)
    if result.missing:
        report.skip(f"{label} reachability", "ping is not available")
        return {}
    report.used("ping")
    stats = parse_ping(result.stdout)
    if stats["loss"] is None:
        report.fact(f"{label} {host}: no answer to ping ({result.problem() or 'unreadable output'})")
        report.flag(f"{label} {host} does not answer ping")
        return {"loss": 100.0}
    report.fact(f"{label} {host}: {stats['loss']:g}% loss" + (f", {stats['avg_ms']:g} ms average"
                                                            if stats["avg_ms"] is not None else ""))
    if stats["loss"] >= 100:
        report.flag(f"{label} {host} unreachable (100% ping loss)")
    elif stats["loss"] > 0:
        report.flag(f"{label} {host}: {stats['loss']:g}% packet loss")
    return stats


def _common(report: Report, os_name: str, interfaces: list[dict[str, Any]], routes: list[dict[str, Any]],
            dns: list[str], ports: list[dict[str, Any]], target: str, port: int | None) -> None:
    shown = [item for item in interfaces if not item.get("loopback")]
    for item in shown:
        report.fact(f"interface {item['name']}: {item['state']}"
                    + (f", {', '.join(item['addresses'])}" if item["addresses"] else ", no address"))
    report.data["interfaces"] = shown
    if not any(item["addresses"] and str(item["state"]).lower() in ("up", "active", "unknown") for item in shown):
        report.flag("no network interface is up with an address")
    report.data["gateway"] = routes[0]["gateway"] if routes else ""
    if routes:
        report.fact("default gateway: " + ", ".join(f"{r['gateway']} via {r['device']}" for r in routes))
        report.data["gateway_ping"] = _ping(report, os_name, routes[0]["gateway"], "gateway")
    else:
        report.flag("no default route: the computer cannot reach anything outside the local network")
    report.data["dns_servers"] = dns
    report.fact(f"DNS servers: {', '.join(dns) if dns else 'none'}")
    if not dns:
        report.flag("no DNS server configured")
    name = target or DEFAULT_LOOKUP
    addresses, error = lookup(name)
    report.source(f"name lookup of {name} (system resolver)")
    report.data["lookup"] = {"name": name, "addresses": addresses, "error": error}
    if addresses:
        report.fact(f"name lookup {name}: {', '.join(addresses[:4])}")
    else:
        report.fact(f"name lookup {name} FAILED: {error}")
        gateway_ok = (report.data.get("gateway_ping") or {}).get("loss", 100) < 100
        report.flag(f"name lookup of {name} fails" + (" while the gateway answers: a DNS problem" if gateway_ok
                                                       else ""))
    if target:
        _ping(report, os_name, target, "target")
        if port:
            problem = connect(target, port)
            report.source(f"TCP connection to {target}:{port}")
            report.data["connect"] = problem
            if problem:
                report.fact(f"TCP {target}:{port}: FAILED ({problem})")
                report.flag(f"cannot open TCP {target}:{port}: {problem}")
            else:
                report.fact(f"TCP {target}:{port}: open")
    if ports:
        exposed = [p for p in ports if p["address"] in ("0.0.0.0", "::", "*", "[::]", "")]
        local = [p for p in ports if p not in exposed]
        report.fact(f"listening on ALL interfaces ({len(exposed)}): " + ", ".join(
            f"{p['proto']} {p['port']} {p['process']}" for p in exposed[:25]))
        if local:
            report.fact(f"listening on one address ({len(local)}): " + ", ".join(
                f"{p['proto']} {p['address']}:{p['port']} {p['process']}" for p in local[:25]))
        report.data["ports"] = ports


# --------------------------------------------------------------------------- #
# Collection per OS
# --------------------------------------------------------------------------- #

def collect_linux(report: Report, target: str, port: int | None) -> None:
    interfaces, routes, dns, ports = [], [], [], []
    result = commands.run(["ip", "-j", "addr"], timeout=10)
    if report.command(result, "interfaces", "ip"):
        interfaces = parse_ip_addr(result.stdout)
    result = commands.run(["ip", "-j", "route"], timeout=10)
    if report.command(result, "routes", "ip"):
        routes = parse_ip_route(result.stdout)
    if commands.which("resolvectl"):
        result = commands.run(["resolvectl", "status", "--no-pager"], timeout=10)
        if report.command(result, "DNS", "resolvectl"):
            dns = parse_resolvectl(result.stdout)
    if not dns:
        try:
            with open("/etc/resolv.conf", encoding="utf-8") as handle:
                dns = parse_resolv_conf(handle.read())
            report.source("/etc/resolv.conf")
        except OSError:
            pass
    if commands.which("nmcli"):
        devices = commands.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"], timeout=10)
        if report.command(devices, "NetworkManager devices", "nmcli"):
            for device in parse_nmcli_devices(devices.stdout):
                if device["type"] in ("wifi", "ethernet") :
                    report.fact(f"NetworkManager {device['device']} ({device['type']}): {device['state']}"
                                + (f", connection {device['connection']}" if device["connection"] else ""))
        wifi = commands.run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                             "--rescan", "no"], timeout=15)
        if wifi.ok:
            _wifi(report, parse_nmcli_wifi(wifi.stdout))
    result = commands.run(["ss", "-H", "-tulpn"], timeout=10)
    if report.command(result, "listening ports", "ss"):
        ports = parse_ss(result.stdout)
        if any(p["process"] == "?" for p in ports):
            report.fact("ports of other users' processes show no process name (that needs administrator rights)")
    _common(report, "linux", interfaces, routes, dns, ports, target, port)


def _wifi(report: Report, wifi: dict[str, Any] | None) -> None:
    if not wifi:
        return
    report.fact(f"Wi-Fi network in use: {wifi['ssid']}, signal {wifi['signal']}%, security {wifi['security'] or '?'}")
    report.data["wifi"] = wifi
    if wifi.get("signal") is not None and wifi["signal"] < WIFI_WEAK:
        report.flag(f"weak Wi-Fi signal ({wifi['signal']}%)")


WINDOWS_SCRIPT = (
    "$c = Get-NetIPConfiguration | ForEach-Object { [pscustomobject]@{name=$_.InterfaceAlias; "
    "state=[string]$_.NetAdapter.Status; addresses=@($_.IPv4Address.IPAddress + $_.IPv6Address.IPAddress); "
    "gateway=@($_.IPv4DefaultGateway.NextHop); dns=@($_.DNSServer.ServerAddresses)} }; "
    "$names = @{}; Get-Process | ForEach-Object { $names[$_.Id] = $_.ProcessName }; "
    "$t = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{"
    "proto='tcp'; address=$_.LocalAddress; port=[string]$_.LocalPort; "
    "process=($names[[int]$_.OwningProcess] + ' (pid ' + $_.OwningProcess + ')')} }; "
    "$u = Get-NetUDPEndpoint -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{"
    "proto='udp'; address=$_.LocalAddress; port=[string]$_.LocalPort; "
    "process=($names[[int]$_.OwningProcess] + ' (pid ' + $_.OwningProcess + ')')} }; "
    "[pscustomobject]@{interfaces=@($c); ports=@($t) + @($u)} | ConvertTo-Json -Depth 4 -Compress")


def parse_netsh_wlan(text: str) -> dict[str, Any] | None:
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            values[key.strip().lower()] = value.strip()
    if "ssid" not in values:
        return None
    signal = values.get("signal", "").rstrip("%")
    return {"ssid": values["ssid"], "signal": int(signal) if signal.isdigit() else None,
            "security": values.get("authentication", "")}


def collect_windows(report: Report, target: str, port: int | None) -> None:
    result = commands.run_powershell(WINDOWS_SCRIPT, timeout=40)
    interfaces, routes, dns, ports = [], [], [], []
    if report.command(result, "network configuration", "Get-NetIPConfiguration / Get-NetTCPConnection"):
        data = json.loads(result.stdout.strip() or "{}")
        for item in data.get("interfaces") or []:
            interfaces.append({"name": item.get("name"), "state": str(item.get("state") or "?"),
                               "addresses": [a for a in item.get("addresses") or [] if a], "loopback": False})
            routes += [{"gateway": g, "device": item.get("name"), "metric": 0} for g in item.get("gateway") or [] if g]
            dns += [server for server in item.get("dns") or [] if server and server not in dns]
        ports = [p for p in data.get("ports") or [] if isinstance(p, dict)]
    wlan = commands.run(["netsh", "wlan", "show", "interfaces"], timeout=10)
    if wlan.ok:
        report.source(wlan.display)
        _wifi(report, parse_netsh_wlan(wlan.stdout))
    _common(report, "windows", interfaces, routes, dns, ports, target, port)


def collect_macos(report: Report, target: str, port: int | None) -> None:
    interfaces, routes, dns, ports = [], [], [], []
    result = commands.run(["ifconfig"], timeout=10)
    if report.command(result, "interfaces", "ifconfig"):
        interfaces = parse_ifconfig(result.stdout)
    result = commands.run(["netstat", "-rn", "-f", "inet"], timeout=10)
    if report.command(result, "routes", "netstat"):
        routes = parse_netstat_default(result.stdout)
    result = commands.run(["scutil", "--dns"], timeout=10)
    if report.command(result, "DNS", "scutil"):
        dns = parse_scutil_dns(result.stdout)
    result = commands.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"], timeout=20)
    if report.command(result, "listening ports", "lsof"):
        ports = parse_lsof_listen(result.stdout)
    _common(report, "macos", interfaces, routes, dns, ports, target, port)


def collect(os_name: str, target: str = "", port: Any = None) -> Report:
    report = Report("sys_network", os_name)
    target = (target or "").strip()
    if target and not valid_host(target):
        report.skip("target", f"'{target[:80]}' is not a host name or an IP address")
        target = ""
    try:
        port_number = int(port) if port not in (None, "", 0) else None
    except (TypeError, ValueError):
        port_number = None
    if port_number is not None and not 0 < port_number < 65536:
        port_number = None
    {"windows": collect_windows, "macos": collect_macos}.get(os_name, collect_linux)(report, target, port_number)
    return report
