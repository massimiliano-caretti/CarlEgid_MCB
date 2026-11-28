"""
SSRF guard for the addresses CarlEgid connects to on its own behalf: MCP servers and the OAuth endpoints they
advertise (LibreChat CVE-2026-31945: a server-controlled URL made the backend call internal services).

Two kinds of address:
  owner-typed       the MCP server address the owner wrote in Settings: a server on this computer or on the home
                    network is a legitimate choice, so private addresses are allowed
  server-controlled every address learned FROM a server (protected-resource metadata, authorization server,
                    token / registration / authorization endpoints, the WWW-Authenticate resource_metadata link):
                    https and a public address, unless it is on the same host as the owner-typed MCP address (a
                    local MCP server with its own local sign-in service)

Always refused, whoever chose the address: schemes other than http(s), credentials in the URL (user:pass@),
link-local addresses (169.254.0.0/16 and fe80::/10: the cloud metadata services), multicast, unspecified and
reserved addresses, and CarlEgid's own engine / interface ports on this computer (a request from this computer is
treated as the owner: reaching them would act with the owner's powers).

The check resolves the host name and checks EVERY address it resolves to; guard_hooks() repeats it on every request
an HTTP client sends (redirects included), which narrows DNS-rebinding to the window between the check and the
connection of that same request.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Awaitable, Callable, Iterable
from urllib.parse import urlsplit

from engine.core.platform.network import is_this_computer

Resolver = Callable[[str, int], Awaitable[list[str]]]


class UrlRefused(PermissionError):
    """An address the guard does not allow; the message says why (shown to the owner)."""


def _parse(host: str):
    try:
        address = ipaddress.ip_address((host or "").strip("[]").split("%")[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _default_port(scheme: str, port: int | None) -> int:
    return port or (443 if scheme == "https" else 80)


def protected_ports() -> set[int]:
    """The engine, interface and artifacts ports of this CarlEgid (read from the settings; the defaults if unavailable)."""
    try:
        from engine.core.settings import get_settings
        server = get_settings().server
        return {int(server.engine_port), int(server.interface_port), int(server.artifacts_port)} - {0}
    except Exception:              # settings not loadable (a script, a test without configuration)
        return {8780, 8781, 8782}


async def _system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def static_problem(url: str) -> str | None:
    """Checks that need no network: scheme, host, no credentials inside the address."""
    try:
        parts = urlsplit(str(url or "").strip())
        _ = parts.port                             # raises on a non-numeric port
    except ValueError:
        return "not a valid address"
    if parts.scheme not in ("http", "https"):
        return "only http:// or https:// addresses are allowed"
    if not parts.hostname:
        return "the address has no host"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "credentials inside the address (user:password@) are not allowed"
    return None


def same_host(url: str, other: str) -> bool:
    try:
        return (urlsplit(url).hostname or "").lower() == (urlsplit(other).hostname or "").lower() != ""
    except ValueError:
        return False


def same_origin(url: str, other: str) -> bool:
    """Same scheme, host and port (default ports made explicit)."""
    try:
        a, b = urlsplit(str(url)), urlsplit(str(other))
        return (a.scheme, (a.hostname or "").lower(), _default_port(a.scheme, a.port)) == \
               (b.scheme, (b.hostname or "").lower(), _default_port(b.scheme, b.port)) and bool(a.hostname)
    except ValueError:
        return False


async def url_problem(url: str, *, allow_private: bool, require_https: bool = False,
                      ports: Iterable[int] | None = None, resolver: Resolver | None = None) -> str | None:
    """
    None when CarlEgid may connect to `url`, otherwise the reason. allow_private: private / loopback addresses are
    accepted (owner-typed addresses); require_https: plain http refused (server-controlled addresses).
    """
    problem = static_problem(url)
    if problem:
        return problem
    parts = urlsplit(str(url).strip())
    if require_https and parts.scheme != "https":
        return "this address must use https://"
    port = _default_port(parts.scheme, parts.port)
    blocked_ports = set(ports) if ports is not None else protected_ports()
    literal = _parse(parts.hostname or "")
    try:
        addresses = [str(literal)] if literal is not None else await (resolver or _system_resolver)(parts.hostname, port)
    except OSError:
        return f"address not reachable: {parts.hostname}"
    if not addresses:
        return f"address not reachable: {parts.hostname}"
    for raw in addresses:
        address = _parse(raw)
        if address is None:
            return f"unexpected address for {parts.hostname}"
        if address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved:
            return f"{parts.hostname} points to a reserved or link-local address (e.g. a cloud metadata service)"
        local = address.is_loopback or is_this_computer(str(address))
        if local and port in blocked_ports:
            return "the address points to CarlEgid itself"
        private = local or address.is_private or not address.is_global
        if private and not allow_private:
            return f"{parts.hostname} is an internal network address: not allowed here"
    return None


async def check_url(url: str, **options) -> None:
    """url_problem() that raises UrlRefused."""
    problem = await url_problem(url, **options)
    if problem:
        raise UrlRefused(problem)


async def server_url_problem(url: str, owner_url: str, resolver: Resolver | None = None,
                             ports: Iterable[int] | None = None) -> str | None:
    """
    Rule for a server-controlled address (OAuth metadata and endpoints) learned from the MCP server at `owner_url`:
    on the same host as that server it follows the owner-typed rule, anywhere else it must be public https.
    """
    if same_host(url, owner_url):
        return await url_problem(url, allow_private=True, resolver=resolver, ports=ports)
    return await url_problem(url, allow_private=False, require_https=True, resolver=resolver, ports=ports)


def guard_hooks(check: Callable[[str], Awaitable[str | None]]) -> dict:
    """Event hooks for an httpx / httpx2 client: every request (redirects included) is checked before it leaves."""
    async def on_request(request) -> None:
        problem = await check(str(request.url))
        if problem:
            raise UrlRefused(problem)
    return {"request": [on_request]}
