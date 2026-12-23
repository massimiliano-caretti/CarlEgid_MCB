"""
Who may reach the interface's server (interface/serve_interface.py): the DNS-rebinding Host check and the local
network / private VPN rule, the same as the engine's (engine/security/auth/access_policy.py,
engine/core/platform/network.py). Kept apart so the server file holds the serving only.
"""

from __future__ import annotations

import ipaddress

LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


def _split_host(value: str | None) -> str:
    """Host name of a Host header, lowercase, without port and IPv6 brackets."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        return value[1:value.find("]")] if "]" in value else value[1:]
    if value.count(":") == 1:
        value = value.split(":", 1)[0]
    return value.rstrip(".")


def _machine_names() -> set[str]:
    import socket

    try:
        name = socket.gethostname().strip().lower().rstrip(".")
    except OSError:
        return set()
    short = name.split(".", 1)[0]
    return {name, short, f"{short}.local"} if name else set()


def host_allowed(host: str | None, extra_names=()) -> bool:
    """
    True when the Host header cannot come from DNS rebinding: an address (rebinding needs a NAME), a loopback name,
    this computer's names or one of server.allowed_hosts. No Host at all (HTTP/1.0 tools) is accepted: browsers
    always send it.
    """
    if host is None:
        return True
    name = _split_host(host)
    if not name:
        return False
    try:
        ipaddress.ip_address(name.split("%", 1)[0])
        return True
    except ValueError:
        pass
    if name in LOOPBACK_NAMES or name.endswith(".localhost"):
        return True
    return name in _machine_names() or name in {_split_host(str(n)) for n in extra_names or ()}


SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")      # Tailscale peers (also carrier-grade NAT)
VPN_INTERFACE_PREFIXES = ("tailscale", "wg", "ts", "utun", "zt")
VPN_ACCESS = {"enabled": True}                                     # server.vpn_access (set in main)


def _vpn_address(address: ipaddress.IPv4Address) -> bool:
    """True when `address` belongs to a VPN interface of this computer (Linux; same rule as engine/core/platform/network.py)."""
    try:
        import fcntl
        import socket
        import struct

        for _, name in socket.if_nameindex():
            if not name.lower().startswith(VPN_INTERFACE_PREFIXES):
                continue
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                try:
                    packed = fcntl.ioctl(probe.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))
                except OSError:
                    continue
            if socket.inet_ntoa(packed[20:24]) == str(address):
                return True
    except (ImportError, OSError, AttributeError):
        return False
    return False


def _address(host: str | None):
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address


def is_local_network(host: str) -> bool:
    address = _address(host)
    return bool(address and (address.is_private or address.is_loopback or address.is_link_local))


def is_vpn_peer(host: str, server_address: str | None) -> bool:
    """A peer of this computer's private VPN (100.64.0.0/10) that reached it at its own VPN address."""
    address, server = _address(host), _address(server_address)
    if not VPN_ACCESS["enabled"] or not isinstance(address, ipaddress.IPv4Address) or address not in SHARED_ADDRESS_SPACE:
        return False
    return server is not None and server in SHARED_ADDRESS_SPACE and _vpn_address(server)


_CONTAINER_LINK: list = []        # engine/core/container_link.py, loaded once by file (stdlib only: no engine import)


def container_kit_file(method: str, path: str) -> bool:
    """A GET / HEAD of the container add-on's kit files (engine/core/container_link.py, the one rule): forwarded to the
    engine at any address so the browser imports the kit from this page's own origin (script-src 'self')."""
    if method not in ("GET", "HEAD") or not path.startswith("/api/ext/container/"):
        return False
    if not _CONTAINER_LINK:
        import importlib.util
        from pathlib import Path

        spec = importlib.util.spec_from_file_location(
            "carlegid_container_link", Path(__file__).resolve().parents[1] / "engine" / "core" / "container_link.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _CONTAINER_LINK.append(module)
    from urllib.parse import unquote

    return _CONTAINER_LINK[0].static_request(method, unquote(path))
