"""
Network addresses: who is connecting and where the agent may go.

  is_this_computer(host)   the request comes from this same computer (the owner)
  is_local_network(host)   the request comes from the home/office network (private addresses), or from a peer of
                           a private VPN this computer is connected to (Tailscale's 100.64.0.0/10, only while a
                           VPN interface of this computer has an address there; server.vpn_access)
  check_public_url(url)    for users connected from the network: the agent can open only
                           public sites, not the internal services (engine, Ollama, ComfyUI,
                           home router...). Protects against "SSRF" requests.
  resolve_public_url(url)  the same check, also returning the checked address, and
  resolve_own_url(url, origins)  its other side: only this computer (or a private origin the owner configured), for
                           the probes of the memories' local addresses (never a public one)
  pinned_request(url, ip)  the request rewritten to connect to that address (the name kept for Host and TLS), so a
                           name re-resolved between the check and the connection cannot reach a blocked address
  credential_url_problem(url)  "" when a credential (an API key, collector headers) may be sent to this address:
                           https, or plain http only to this computer or a private address; otherwise why not
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from urllib.parse import urlsplit

OWN_ADDRESSES_REFRESH_S = 60
_own_addresses: set[str] = set()
_own_addresses_time = 0.0
# Private VPNs: the interfaces they create and the "shared address space" Tailscale gives to its peers
VPN_INTERFACE_PREFIXES = ("tailscale", "wg", "ts", "utun", "zt")
SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")
_vpn_access = True
_vpn_addresses: dict[str, list[str]] = {}
_vpn_addresses_time = 0.0


def _parse(host: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        address = ipaddress.ip_address((host or "").strip("[]"))
    except ValueError:
        return None
    # IPv4 addresses written in IPv6 form (::ffff:192.168.1.5)
    return address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped else address


def own_addresses() -> set[str]:
    """IP addresses of this computer (refreshed every minute: with DHCP they can change)."""
    global _own_addresses, _own_addresses_time
    if time.monotonic() - _own_addresses_time < OWN_ADDRESSES_REFRESH_S and _own_addresses:
        return _own_addresses
    found: set[str] = set()
    try:
        found |= {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None)}
    except OSError:
        pass
    try:
        # Main address on the network: "connecting" a UDP socket sends no packet
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    found |= {a for addresses in vpn_interface_addresses().values() for a in addresses}   # e.g. the tailnet address
    _own_addresses, _own_addresses_time = found, time.monotonic()
    return found


def interface_ipv4(name: str) -> str | None:
    """IPv4 address of a network interface (Linux ioctl; None elsewhere or without an address)."""
    try:
        import fcntl
        import struct

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            packed = fcntl.ioctl(probe.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))   # SIOCGIFADDR
        return socket.inet_ntoa(packed[20:24])
    except (ImportError, OSError, ValueError):
        return None


def vpn_interface_addresses() -> dict[str, list[str]]:
    """{interface: [IPv4]} of the VPN interfaces of this computer (tailscale0, wg0...), refreshed every minute."""
    global _vpn_addresses, _vpn_addresses_time
    if time.monotonic() - _vpn_addresses_time < OWN_ADDRESSES_REFRESH_S:
        return _vpn_addresses
    found: dict[str, list[str]] = {}
    try:
        names = [name for _, name in socket.if_nameindex()]
    except (AttributeError, OSError):
        names = []
    for name in names:
        if name.lower().startswith(VPN_INTERFACE_PREFIXES):
            address = interface_ipv4(name)
            found[name] = [address] if address else []
    _vpn_addresses, _vpn_addresses_time = found, time.monotonic()
    return found


def configure_vpn_access(enabled: bool) -> None:
    """server.vpn_access: peers of a private VPN of this computer count as local network (they still sign in)."""
    global _vpn_access
    _vpn_access = bool(enabled)


def _vpn_peer(address, server_address: str | None) -> bool:
    """
    A Tailscale-style peer (100.64.0.0/10) that reached this computer AT its own VPN address in that range.
    The same range is also used by carrier-grade NAT: a request arriving on another interface is not a VPN peer.
    """
    if not _vpn_access or not isinstance(address, ipaddress.IPv4Address) or address not in SHARED_ADDRESS_SPACE:
        return False
    server = _parse(server_address)
    return server is not None and server in SHARED_ADDRESS_SPACE and any(
        str(server) == own for addresses in vpn_interface_addresses().values() for own in addresses)


def lan_ipv4_addresses() -> list[str]:
    """Private IPv4 addresses of this computer: the ones to use from the other devices."""
    addresses = [_parse(a) for a in own_addresses()]
    return sorted(str(a) for a in addresses
                  if isinstance(a, ipaddress.IPv4Address) and a.is_private and not a.is_loopback
                  and not str(a).startswith("172.17."))          # Docker internal network


def is_this_computer(host: str | None) -> bool:
    address = _parse(host)
    return bool(address and (address.is_loopback or str(address) in own_addresses()))


def is_local_network(host: str | None, server_address: str | None = None) -> bool:
    """
    Local network: private addresses, link-local, this computer, or a peer of its private VPN (server_address: the
    address of this computer the request arrived at, needed to recognise VPN peers). Never the Internet.
    """
    address = _parse(host)
    return bool(address and (address.is_private or address.is_loopback or address.is_link_local
                             or _vpn_peer(address, server_address)))


def credential_url_problem(url: str) -> str:
    """"" when a credential may travel to this address; otherwise why not (a key is never sent in clear over the Internet)."""
    parts = urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "the address must be an http(s) address"
    if parts.scheme == "https" or parts.hostname == "localhost":
        return ""
    address = _parse(parts.hostname)
    if address is not None and (address.is_loopback or address.is_private):
        return ""
    return "plain http is allowed only to this computer or a private address: use https"


def _is_public(address) -> bool:
    # is_global: also excludes the shared address space 100.64.0.0/10 (carrier-grade NAT, Tailscale/VPN peers),
    # which is neither "private" nor public Internet
    return address.is_global and not (address.is_private or address.is_loopback or address.is_link_local
                                      or address.is_multicast or address.is_reserved or address.is_unspecified)


async def check_public_url(url: str) -> str | None:
    """None when the address is a public http(s) site, otherwise the reason for the refusal."""
    return (await resolve_public_url(url))[0]


async def resolve_public_url(url: str) -> tuple[str | None, str | None]:
    """(reason for a refusal or None, the first checked address): EVERY address of the name must be public. The
    address lets the caller connect to what was checked (pinned_request) instead of resolving the name again."""
    parts = urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "only http(s) web addresses are allowed", None
    try:
        port = parts.port or 443
    except ValueError:                                   # "host:99999", "host:abc": urlsplit raises on .port
        return "invalid port in the web address", None
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        return f"address not reachable: {parts.hostname}", None
    checked = None
    for info in infos:
        address = _parse(info[4][0])
        if address is None or not _is_public(address):
            return "internal network address: not allowed for users connected from the network", None
        checked = checked or str(address)
    if checked is None:
        return f"address not reachable: {parts.hostname}", None
    return None, checked


def url_origin(url: str) -> str:
    """"scheme://host:port" of an http(s) address (the default port written), "" for anything else."""
    parts = urlsplit(url or "")
    try:
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    return f"{parts.scheme}://{parts.hostname.lower()}:{port}"


async def resolve_own_url(url: str, allowed_origins: frozenset[str] = frozenset()) -> tuple[str | None, str | None]:
    """
    The other side of the SSRF guard, for probes of this computer's own services (engine/memory/reference_checks):
    (reason for a refusal or None, the first checked address) when EVERY address of the name is this computer, or a
    private address of an origin the owner configured (`allowed_origins`, as url_origin writes them). Never a public
    address; a pinned client connects to the checked address.
    """
    origin = url_origin(url)
    if not origin:
        return "only http(s) web addresses are allowed", None
    parts = urlsplit(url)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 80, type=socket.SOCK_STREAM)
    except OSError:
        return f"address not reachable: {parts.hostname}", None
    checked = None
    for info in infos:
        address = _parse(info[4][0])
        own = address is not None and (address.is_loopback or str(address) in own_addresses())
        configured = address is not None and origin in allowed_origins and not _is_public(address)
        if not (own or configured):
            return "not an address of this computer", None
        checked = checked or str(address)
    return (None, checked) if checked else (f"address not reachable: {parts.hostname}", None)


def pinned_request(url: str, address: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """
    (url, headers, extensions) that connect to `address` (already checked) instead of resolving the name again
    (DNS rebinding: a name that changes its address between the check and the connection): the name stays in the
    Host header and, for https, in the TLS server name and certificate check (httpx's sni_hostname extension).
    """
    parts = urlsplit(url)
    literal = f"[{address}]" if ":" in address else address
    netloc = literal + (f":{parts.port}" if parts.port else "")
    host_header = parts.hostname + (f":{parts.port}" if parts.port else "")
    if ":" in (parts.hostname or ""):
        host_header = f"[{parts.hostname}]" + (f":{parts.port}" if parts.port else "")
    extensions = {"sni_hostname": parts.hostname} if parts.scheme == "https" else {}
    return parts._replace(netloc=netloc).geturl(), {"Host": host_header}, extensions


def public_only_hooks() -> dict:
    """httpx event hook: checks every request, redirects included."""
    async def check(request) -> None:
        problem = await check_public_url(str(request.url))
        if problem:
            raise PermissionError(problem)
    return {"request": [check]}
