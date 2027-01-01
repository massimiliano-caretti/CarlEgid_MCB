"""
Who can do what when several people use CarlEgid together.

Two levels:
  owner         whoever uses CarlEgid from this computer, or an account with the
                "admin" role. Has every power: access to the computer (code, shell,
                desktop, email), any file, settings, backups, users. With
                server.local_owner_proof (on with lan_access or a trusted proxy)
                "this computer" must also prove it is its own user (local_proof.py).
  user          an account connected from another device of the network. Has its own
                chats, memory, documents and generations, but no access to the
                computer: the agent can use only the files of its chats and open
                only public sites.

Nobody enters from the network as a guest: the guest is the owner at their computer.
Requests from the Internet (public addresses) are always refused.
"""

from __future__ import annotations

import asyncio
import functools
import ipaddress
import os
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection

from engine.core.i18n import msg
from engine.core.platform.network import is_local_network, is_this_computer
from engine.security.auth.local_proof import HEADER as PROOF_HEADER, QUERY as PROOF_QUERY, SESSION_PREFIX

ROLE_ADMIN = "admin"
ROLE_USER = "user"
ROLES = (ROLE_ADMIN, ROLE_USER)


@dataclass(frozen=True)
class Access:
    user: dict[str, Any] | None
    local: bool                       # request from this computer

    @property
    def user_id(self) -> str | None:
        return self.user["id"] if self.user else None

    @property
    def owner(self) -> bool:
        """An admin account, or this computer with nobody signed in. A signed-in USER account is never the owner, from
        this computer too (else another account signed in on it would get the owner's private data)."""
        if self.user:
            return self.user.get("role") == ROLE_ADMIN
        return self.local

    @property
    def restricted(self) -> bool:
        return not self.owner


def client_host(connection: HTTPConnection) -> str | None:
    return connection.client.host if connection.client else None


_SANDBOX_CACHE: dict[tuple[str, int], tuple[float, bool]] = {}
SANDBOX_CACHE_S = 30.0                                  # one check per connection (keep-alive reuses it)
_SANDBOX_READER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="peer-sandbox")


def _known_sandbox(connection: HTTPConnection) -> bool | None:
    """The answer kept for this connection, None when it is not known (or too old)."""
    client = connection.client
    cached = _SANDBOX_CACHE.get((str(client.host), int(client.port))) if client else None
    return cached[1] if cached is not None and time.monotonic() - cached[0] < SANDBOX_CACHE_S else None


async def read_sandbox(connection: HTTPConnection) -> None:
    """
    from_sandbox for the event loop: when the engine has children, /proc is read in a thread of its own (the default
    pool may be full of long work) and the answer is kept for from_sandbox. The other requests do not wait for it.
    """
    from engine.security.auth.peer_sandbox import childless

    if sys.platform.startswith("linux") and connection.client and is_this_computer(client_host(connection)) \
            and _known_sandbox(connection) is None and not childless():
        await asyncio.get_running_loop().run_in_executor(_SANDBOX_READER, from_sandbox, connection)


def from_sandbox(connection: HTTPConnection) -> bool:
    """
    The connection comes from a process CarlEgid shut in its sandbox (security review gap #1, peer_sandbox.py): it
    is never "this computer", so it never gets the owner's powers nor passes the gate without an account. One check
    per connection (about 0.03 ms while the engine has no child), cached SANDBOX_CACHE_S.
    """
    from engine.security.auth.peer_sandbox import sandboxed
    client = connection.client
    server = connection.scope.get("server")
    if not client or not server:
        return False
    if (known := _known_sandbox(connection)) is not None:
        return known
    server_host = str(server[0])
    if server_host in ("0.0.0.0", "::", ""):              # bound to every address: the loopback end is the client's
        server_host = str(client.host)
    now = time.monotonic()
    found = sandboxed((str(client.host), int(client.port)), (server_host, int(server[1])), root=str(os.getpid()))
    if len(_SANDBOX_CACHE) > 1024:
        _SANDBOX_CACHE.clear()
    _SANDBOX_CACHE[(str(client.host), int(client.port))] = (now, found)
    return found


def peer_on_this_computer(connection: HTTPConnection) -> bool:
    """The connection's address is this computer's and it is not a sandboxed process (no proof asked: local_proof.py)."""
    return is_this_computer(client_host(connection)) and not from_sandbox(connection)


# The network gate decides once per request whether it is this computer's own user and keeps the answer in the scope
# (the routes read it: no second check); a request that never went through the gate (unit tests of a bare route) is
# decided by its address alone, as before SEC-16b
THIS_COMPUTER_SCOPE_KEY = "carlegid.this_computer"
PROOF_MISSING_SCOPE_KEY = "carlegid.local_proof_missing"   # from this computer, the proof asked and not given


def presented_proof(connection: HTTPConnection) -> str | None:
    """The local proof the request carries: its header, or (GET / HEAD / WebSocket) ?local_proof= with a session."""
    value = connection.headers.get(PROOF_HEADER)
    if value is not None:
        return value.strip()
    scope = connection.scope
    if b"local_proof=" not in (scope.get("query_string") or b""):
        return None
    if scope["type"] != "websocket" and (scope.get("method") or "").upper() not in ("GET", "HEAD"):
        return None
    value = connection.query_params.get(PROOF_QUERY) or ""
    return value if value.startswith(SESSION_PREFIX) else None     # the key itself never travels in an address


def _bearer(connection: HTTPConnection) -> str | None:
    """The key as "Authorization: Bearer <key>": the API key slot of an OpenAI / Anthropic-compatible program of this
    computer (`carlegid start AGENT`, CarlEgid's /v1 with no api_key set) that cannot add a header of its own."""
    value = connection.headers.get("authorization") or ""
    return value[7:].strip() if value[:7].lower() == "bearer " else None


def settle_this_computer(connection: HTTPConnection, proof: Any = None) -> bool:
    """
    The gate's verdict, kept in the scope: this computer's own user = its address (not a sandbox) and, when
    server.local_owner_proof asks for it, a proof (the key or a local session: local_proof.LocalProof).
    """
    verdict = peer_on_this_computer(connection)
    if verdict and proof is not None and proof.required and not proof.proves(presented_proof(connection)) \
            and not proof.is_key(_bearer(connection)):
        verdict = False
        connection.scope[PROOF_MISSING_SCOPE_KEY] = True
    connection.scope[THIS_COMPUTER_SCOPE_KEY] = verdict
    return verdict


def proof_missing(connection: HTTPConnection) -> bool:
    return bool(connection.scope.get(PROOF_MISSING_SCOPE_KEY))


def from_this_computer(connection: HTTPConnection) -> bool:
    """A request of this computer's own user: the gate's verdict (settle_this_computer), else its address."""
    verdict = connection.scope.get(THIS_COMPUTER_SCOPE_KEY)
    return peer_on_this_computer(connection) if verdict is None else verdict


def is_local_request(connection: HTTPConnection) -> bool:
    return from_this_computer(connection)


def user_is_owner(user: dict[str, Any] | None) -> bool:
    """For scheduled tasks (no HTTP request): the guest is the owner."""
    return user is None or user.get("role") == ROLE_ADMIN


# Routes reachable from the network without signing in (the others require an account)
PUBLIC_PATHS = {"/api/health", "/api/version", "/api/tls/authority.crt", "/api/config", "/api/auth/login", "/api/auth/register", "/api/auth/me",
                "/api/auth/oidc/start", "/api/auth/oidc/complete",    # FEAT-20: the provider's sign-in (link: signed in)
                "/api/auth/local/session"}    # SEC-16b: a one-time code traded for a local session (this computer only)


def gate_problem(connection: HTTPConnection, find_user: Callable[[], dict[str, Any] | None]) -> tuple[int, str] | None:
    """
    Check shared by every request: None when the request can go on, otherwise
    (HTTP code, reason). `find_user` is called only when needed (requests from the network).
    """
    host = client_host(connection)
    if from_this_computer(connection):
        return None
    server = connection.scope.get("server")
    if not is_local_network(host, str(server[0]) if server else None):      # LAN, or a peer of this computer's VPN
        return 403, msg("CarlEgid accepts connections only from the local network")
    path = connection.url.path
    if path in PUBLIC_PATHS or path.startswith("/v1/"):       # /v1 has its own API key
        return None
    if path.startswith("/api/browser/"):                     # browser extension: its own pairing token (routes_browser.py)
        return None
    if path.startswith("/scim/v2/"):                         # FEAT-20: the identity provider's own bearer token (scim.py)
        return None
    if path.startswith("/api/desktop-clients/"):             # DESK-14: a desktop client's own token, loopback only
        return None                                           # (desktop_capture.py refuses every other peer)
    if connection.scope.get("method") == "GET" and path.startswith("/api/shared/"):
        return None                                           # shared read-only chats: the link is the key
    if connection.scope.get("method") == "GET" and path.startswith("/a/"):
        return None                                           # artifact pages: the key in the address, or 404
    # Files by id are secret links (images in <img> tags send no headers)
    if (connection.scope.get("method") == "GET" and path.startswith("/api/files/") and path.count("/") == 3
            and not path.endswith("/by-path")):
        return None
    if find_user() is None:
        if proof_missing(connection):
            return 401, msg("Sign-in required: sign in with your account, or open CarlEgid with its launcher on this "
                            "computer (start_carlegid.sh, open_carlegid.sh or carlegid open)")
        return 401, msg("Sign-in required: sign in with your account")
    return None


# ---------------------------------------------------------------------------
# Reverse proxies (server.trusted_proxy)
# ---------------------------------------------------------------------------
# A request from this computer counts as the owner. Behind a reverse proxy on this computer (nginx, Caddy, `tailscale
# serve`) every request would arrive from 127.0.0.1, so the proxy must be named in server.trusted_proxy: its
# X-Forwarded-For then gives the real client, which follows the normal rules. With no trusted proxy (the default) a
# request from this computer carrying proxy headers is refused instead of being taken for the owner; the headers of
# any other peer are ignored (anybody can write them).

PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip")
FORWARDED_SCOPE_KEY = "carlegid.forwarded"      # set on a request whose client was given by a trusted proxy


def trusted_networks(values: Iterable[str] | None) -> tuple:
    """server.trusted_proxy as networks (an address is a /32 or /128 network); invalid entries are skipped."""
    networks = []
    for value in values or ():
        try:
            networks.append(ipaddress.ip_network(str(value).strip(), strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _hop_address(value: str):
    """One X-Forwarded-For entry as an address ("1.2.3.4", "1.2.3.4:5678", "[::1]:80", "::1"); None if invalid."""
    value = value.strip().strip('"')
    if value.startswith("["):
        value = value[1:value.find("]")] if "]" in value else value[1:]
    elif value.count(":") == 1:
        value = value.split(":", 1)[0]
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None
    return address.ipv4_mapped if address.version == 6 and address.ipv4_mapped else address


def _trusted(address, networks: tuple) -> bool:
    return address is not None and any(address.version == network.version and address in network
                                       for network in networks)


def forwarded_client(peer: str | None, headers, networks: tuple) -> tuple[str | None, tuple[int, str] | None]:
    """
    (client, problem): the address the access rules must use for this request, or the reason to refuse it.
      - peer not a trusted proxy: the peer itself; refused when it is this computer and carries proxy headers
        (an untrusted proxy: its clients would be taken for the owner);
      - trusted proxy: the rightmost X-Forwarded-For entry that is not a trusted proxy (the entries on its left were
        written by the client); a proxy on another computer cannot make its client this computer.
    """
    has_proxy_headers = any(name in headers for name in PROXY_HEADERS)
    peer_address = _hop_address(peer or "")
    if not _trusted(peer_address, networks):
        if has_proxy_headers and is_this_computer(peer):
            return peer, (403, msg("Request through a reverse proxy refused: name the proxy in server.trusted_proxy "
                                   "(otherwise its clients would count as the owner of this computer)"))
        return peer, None
    chain = [item for value in headers.getlist("x-forwarded-for") for item in value.split(",") if item.strip()]
    if not chain:
        if has_proxy_headers:
            return peer, (403, msg("Request through a reverse proxy refused: the proxy must send X-Forwarded-For"))
        return peer, None                              # the proxy's computer itself, connected directly
    client = None
    for hop in reversed(chain):
        client = _hop_address(hop)
        if client is None:
            return peer, (400, msg("Invalid X-Forwarded-For header"))
        if not _trusted(client, networks):
            break
    if is_this_computer(str(client)) and not is_this_computer(peer):
        client = peer_address                          # "127.0.0.1" from a proxy on another computer is that computer
    return str(client), None


# ---------------------------------------------------------------------------
# Browser protections: DNS rebinding (Host) and cross-site requests (Origin)
# ---------------------------------------------------------------------------
# A web page cannot read the API (CORS), but without these checks it could still drive it: with DNS rebinding its
# own name points to 127.0.0.1 (the request then carries the attacker's Host), and a "simple" cross-site POST
# (text/plain, form) reaches the routes without a preflight. Clients that are not browsers (CLI, VS Code, scripts)
# send no Origin and use an address of this computer, so they are not affected.

LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
TEST_CLIENT_HOST = "testserver"            # Starlette's TestClient (only when the request really comes from it)


def split_host(value: str | None) -> str:
    """Host name of a Host header or URL netloc, lowercase, without port and IPv6 brackets."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        return value[1:value.find("]")] if "]" in value else value[1:]
    if value.count(":") == 1:
        value = value.split(":", 1)[0]
    return value.rstrip(".")


@functools.lru_cache(maxsize=1)
def machine_names() -> frozenset[str]:
    """Names of this computer (its host name and the mDNS form name.local)."""
    try:
        name = socket.gethostname().strip().lower().rstrip(".")
    except OSError:
        return frozenset()
    if not name:
        return frozenset()
    short = name.split(".", 1)[0]
    return frozenset({name, short, f"{short}.local"})


def is_own_host(host: str, *, lan_access: bool, server_address: str | None = None,
                extra_names: Iterable[str] = ()) -> bool:
    """True when `host` (a Host header value) names this computer: loopback, its own addresses or names."""
    name = split_host(host)
    if not name:
        return False
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        address = None
    if address is not None:
        mapped = address.ipv4_mapped if address.version == 6 else None
        if address.is_loopback or address.is_unspecified or (mapped is not None and mapped.is_loopback):
            return True                             # 0.0.0.0 too: browsers send it to this computer (no DNS involved)
        # The address the connection arrived on is this computer's by definition (also secondary network cards)
        return lan_access and (is_this_computer(name) or (server_address is not None and split_host(server_address) == name))
    if name in LOOPBACK_NAMES or name.endswith(".localhost"):
        return True
    return name in machine_names() or name in {split_host(n) for n in extra_names}


def is_interface_origin(origin: str, *, interface_port: int, lan_access: bool, server_address: str | None = None,
                        extra_names: Iterable[str] = ()) -> bool:
    """The origin of the CarlEgid web interface (any address of this computer, the interface port)."""
    try:
        parts = urlsplit(origin or "")
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or port != interface_port or not parts.hostname:
        return False
    return is_own_host(parts.hostname if ":" not in parts.hostname else f"[{parts.hostname}]", lan_access=lan_access,
                       server_address=server_address, extra_names=extra_names)


def _from_test_client(connection: HTTPConnection) -> bool:
    """Starlette's TestClient marks its requests with this extension; uvicorn never sets it."""
    return "http.response.debug" in (connection.scope.get("extensions") or {})


def _same_origin_as_host(origin: str, host: str | None, extra_names: Iterable[str]) -> bool:
    """The Origin names the host the request was sent to, and that host is one of server.allowed_hosts."""
    try:
        name = (urlsplit(origin or "").hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return bool(name) and name == split_host(host) and name in {split_host(n) for n in extra_names}


def browser_problem(connection: HTTPConnection, *, interface_port: int, lan_access: bool,
                    extension_origin: Callable[[str], bool] | None = None,
                    extra_names: Iterable[str] = ()) -> tuple[int, str] | None:
    """
    Host and Origin check shared by every request (None = it can go on):
      - the Host must be an address or name of this computer (DNS rebinding);
      - requests that change something (and WebSockets) carrying an Origin must come from the CarlEgid interface
        (or, on /api/browser/, from the browser extension): other web pages are refused (cross-site requests).
    """
    headers = connection.headers
    server = connection.scope.get("server")
    server_address = str(server[0]) if server else None
    host = headers.get("host")
    if host is not None:
        own = is_own_host(host, lan_access=lan_access, server_address=server_address, extra_names=extra_names)
        if not own and not (split_host(host) == TEST_CLIENT_HOST and _from_test_client(connection)):
            return 403, msg("Request refused: CarlEgid answers only at the addresses of this computer")
    origin = headers.get("origin")
    method = connection.scope.get("method") or "GET"
    if origin is None or (connection.scope["type"] == "http" and method in SAFE_METHODS):
        return None
    if is_interface_origin(origin, interface_port=interface_port, lan_access=lan_access, server_address=server_address,
                           extra_names=extra_names):
        return None
    if connection.scope.get(FORWARDED_SCOPE_KEY) and _same_origin_as_host(origin, host, extra_names):
        return None                    # through a trusted proxy: the page it serves at one of the allowed_hosts names
    if extension_origin is not None and connection.url.path.startswith("/api/browser/") and extension_origin(origin):
        return None
    return 403, msg("Request refused: it comes from a web page that is not the CarlEgid interface")
