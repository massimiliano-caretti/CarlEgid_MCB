"""
The scan of the user's HOME network only (nmap), and the devices this computer already knows (ARP / neighbour table).

Target rule, checked BEFORE anything runs: only literal private addresses or ranges (IPv4 10/8, 172.16/12, 192.168/16,
100.64/10 shared address space, 169.254/16 link-local; IPv6 fc00::/7 unique local, fe80::/10 link-local; loopback for
this computer). Never a public address, never a host name (a name could resolve to anything), never a range wider
than security_agent.max_scan_hosts addresses. Every scan is confirmed by the user (the tool's always_confirm).

The nmap command is a fixed profile (no option of the model reaches it):
  devices   -sn                         who is on the network (ping / ARP discovery, no port touched)
  services  -sT -sV --top-ports N --open  the open services of the devices and their versions (a normal TCP
                                          connection: no raw packets, no root, no exploit, no script)
Output: nmap XML (-oX), parsed here; an nmap XML file saved by the user is read the same way.
"""

from __future__ import annotations

import ipaddress
import re
import xml.etree.ElementTree as ET

PROFILES = ("devices", "services")
DEFAULT_TOP_PORTS = 100
SHARED_SPACE = ipaddress.ip_network("100.64.0.0/10")
PRIVATE_V4 = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                                                 "127.0.0.0/8")] + [SHARED_SPACE]
PRIVATE_V6 = [ipaddress.ip_network(n) for n in ("fc00::/7", "fe80::/10", "::1/128")]


class TargetRefused(ValueError):
    """The target is not a private address of the home network."""


def _private_network(network: ipaddress._BaseNetwork) -> bool:
    ranges = PRIVATE_V4 if network.version == 4 else PRIVATE_V6
    return any(network.subnet_of(r) for r in ranges if r.version == network.version)


def check_target(target: str, max_hosts: int) -> str:
    """The normalized target (an address or a CIDR range), or TargetRefused with the reason."""
    text = str(target or "").strip()
    if not text:
        raise TargetRefused("no target: give a private address or range such as 192.168.1.0/24")
    if re.search(r"[\s,;]", text) or text.startswith("-"):
        raise TargetRefused("one address or one range only, without options")
    try:
        network = ipaddress.ip_network(text.split("%")[0], strict=False)
    except ValueError:
        raise TargetRefused(f"'{text}' is not an IP address or a CIDR range: host names and address ranges with "
                            "dashes are refused (a name may point anywhere)") from None
    if not _private_network(network):
        raise TargetRefused(f"{network} is not a private home-network range: CarlEgid scans only your own network "
                            "(10.x, 172.16-31.x, 192.168.x, fc00::/7, fe80::/10), never a public address")
    if network.num_addresses > max_hosts:
        raise TargetRefused(f"{network} has {network.num_addresses} addresses, more than the limit of {max_hosts} "
                            "(security_agent.max_scan_hosts): scan your own subnet, e.g. a /24")
    return str(network) if network.num_addresses > 1 else str(network.network_address)


def nmap_argv(profile: str, target: str, top_ports: int = DEFAULT_TOP_PORTS) -> list[str]:
    """The fixed nmap command of a profile (output XML on stdout)."""
    v6 = ["-6"] if ":" in target else []
    if profile == "devices":
        return ["nmap", *v6, "-sn", "-T3", "-oX", "-", target]
    if profile == "services":
        ports = max(1, min(int(top_ports or DEFAULT_TOP_PORTS), 1000))
        return ["nmap", *v6, "-sT", "-sV", "--version-light", "--top-ports", str(ports), "--open", "-T3", "-oX", "-",
                target]
    raise ValueError(f"unknown profile {profile!r}: {', '.join(PROFILES)}")


def safe_xml(text: str) -> ET.Element:
    """The root of an untrusted XML document, refusing entity declarations (no entity expansion attacks)."""
    if re.search(r"<!ENTITY", text or "", re.I):
        raise ValueError("XML with entity declarations is refused")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:                 # truncated or not XML
        raise ValueError(f"malformed XML: {exc}") from None


def parse_nmap_xml(text: str) -> dict:
    """{"hosts": [{address, mac, vendor, hostname, state, ports: [{port, proto, state, service, product, version}]}],
    "args": the command line, "summary": the run stats}."""
    root = safe_xml(text)
    if root.tag != "nmaprun":
        raise ValueError("not an nmap XML report")
    hosts = []
    for host in root.findall("host"):
        state = (host.find("status").get("state") if host.find("status") is not None else "")
        entry = {"address": "", "mac": "", "vendor": "", "hostname": "", "state": state, "ports": []}
        for address in host.findall("address"):
            kind = address.get("addrtype")
            if kind in ("ipv4", "ipv6"):
                entry["address"] = address.get("addr", "")
            elif kind == "mac":
                entry["mac"], entry["vendor"] = address.get("addr", ""), address.get("vendor", "")
        name = host.find("hostnames/hostname")
        if name is not None:
            entry["hostname"] = name.get("name", "")
        for port in host.findall("ports/port"):
            port_state = port.find("state")
            service = port.find("service")
            entry["ports"].append({
                "port": int(port.get("portid", "0")), "proto": port.get("protocol", ""),
                "state": port_state.get("state", "") if port_state is not None else "",
                "service": service.get("name", "") if service is not None else "",
                "product": service.get("product", "") if service is not None else "",
                "version": service.get("version", "") if service is not None else ""})
        hosts.append(entry)
    finished = root.find("runstats/finished")
    counts = root.find("runstats/hosts")
    return {"args": root.get("args", ""), "hosts": hosts,
            "summary": {"up": int(counts.get("up", 0)) if counts is not None else len(hosts),
                        "total": int(counts.get("total", 0)) if counts is not None else len(hosts),
                        "elapsed_s": float(finished.get("elapsed", 0)) if finished is not None else None}}


def parse_neighbours(text: str, os_name: str) -> list[dict]:
    """The neighbour / ARP table: Linux `ip neigh`, Windows / macOS `arp -a`. Only devices this computer has talked to."""
    rows = []
    for line in (text or "").splitlines():
        if os_name == "linux":
            match = re.match(r"^(\S+)\s+dev\s+(\S+)(?:\s+lladdr\s+(\S+))?.*?\s(\w+)$", line.strip())
            if match and match.group(3) and match.group(4) not in ("FAILED", "INCOMPLETE"):
                rows.append({"address": match.group(1), "mac": match.group(3), "interface": match.group(2),
                             "state": match.group(4)})
        elif os_name == "windows":
            match = re.match(r"^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F-]{17})\s+(\w+)", line)
            if match:
                rows.append({"address": match.group(1), "mac": match.group(2).replace("-", ":").lower(),
                             "interface": "", "state": match.group(3)})
        else:
            match = re.match(r"^\S+\s+\(([\d.]+)\)\s+at\s+([0-9a-f:]+)\s+on\s+(\S+)", line.strip())
            if match:
                rows.append({"address": match.group(1), "mac": match.group(2), "interface": match.group(3),
                             "state": ""})
    return [r for r in rows if not r["address"].startswith(("224.", "239.", "255.")) and r["mac"] != "ff:ff:ff:ff:ff:ff"]


def local_networks(addresses_text: str) -> list[str]:
    """Private IPv4 networks of this computer from `ip -o -4 addr` (Linux) or any text with 'a.b.c.d/nn'."""
    found = []
    for match in re.finditer(r"(\d+\.\d+\.\d+\.\d+)/(\d+)", addresses_text or ""):
        try:
            network = ipaddress.ip_network(f"{match.group(1)}/{match.group(2)}", strict=False)
        except ValueError:
            continue
        if _private_network(network) and not network.is_loopback and str(network) not in found:
            found.append(str(network))
    return found


RISKY_SERVICES = {"telnet": "clear-text login", "ftp": "clear-text login", "microsoft-ds": "file sharing (SMB)",
                  "netbios-ssn": "file sharing (NetBIOS)", "ms-wbt-server": "remote desktop", "vnc": "remote screen",
                  "upnp": "UPnP: devices can open ports on the router by themselves", "mysql": "database",
                  "redis": "database without password by default", "mongodb": "database", "rtsp": "camera stream"}


def host_findings(scan: dict) -> list[dict]:
    """One line per open service worth a look: risky service names, or an HTTP admin page without HTTPS."""
    notes = []
    for host in scan.get("hosts", []):
        for port in host.get("ports", []):
            if port.get("state") != "open":
                continue
            why = RISKY_SERVICES.get(port.get("service", ""))
            if not why and port.get("service") == "http" and port["port"] in (80, 8080):
                why = "web page without encryption (often a device's admin page: change its default password)"
            if why:
                notes.append({"address": host["address"], "hostname": host.get("hostname", ""),
                              "vendor": host.get("vendor", ""), "port": port["port"], "service": port.get("service"),
                              "product": " ".join(filter(None, (port.get("product"), port.get("version")))),
                              "why": why})
    return notes
