"""
"Limited" network of the sandbox: a host allowlist, GET / HEAD only, through a small filtering proxy started by CarlEgid.

Besides off / on, a sandboxed run can get the limited network (agent.sandbox_network_limited, off by default; the
hosts come from agent.sandbox_limited_presets + agent.sandbox_limited_hosts).

How it is enforced (bubblewrap, task profile):
  - the run gets its own network namespace with NO network (bubblewrap --unshare-net: only a loopback)
  - this proxy listens on a Unix socket in a private folder of the host ($XDG_RUNTIME_DIR/carlegid-net-<pid>/<key>/,
    mode 0700); only that folder is bound into the sandbox (a Unix socket crosses network namespaces, nothing else)
  - a relay (engine/sandbox/network/relay.py, standard library only) starts inside the sandbox before the command, listens
    on 127.0.0.1:<port> of the sandbox loopback, forwards to the socket and sets HTTP(S)_PROXY for the command
  The proxy is therefore the only way out: a program that ignores the proxy variables finds no network at all
  (fails closed).

What the proxy lets through:
  - hosts of the allowlist only (exact names, or "*.example.org" for its sub-domains), port 80 for http:// and 443
    for HTTPS tunnels (CONNECT); an IP address only when listed literally; never an address of this computer or of
    a private / link-local / reserved network, whatever the name resolves to (no way to reach Ollama, the CarlEgid
    server or the LAN); the checked address is the one connected to (no second DNS lookup)
  - GET and HEAD without a body; any other method gets 405, a body or a malformed request 400
  - HTTPS is inspected: the proxy completes the tunnel's TLS with a certificate for the host signed by a certificate
    authority generated in memory when the proxy starts (its private key is never written to disk nor visible in
    the sandbox; only the public certificate is bound, and the relay points SSL_CERT_FILE, REQUESTS_CA_BUNDLE,
    PIP_CERT, NODE_EXTRA_CA_CERTS, GIT_SSL_CAINFO... at it), reads the method, and opens its own verified TLS
    connection to the real host. This needs the optional `cryptography` package; without it every CONNECT is refused
    (fails closed: only plain http:// works). A tool with its own certificate store fails the handshake (fails closed).
  - one request per connection (the proxy answers with Connection: close); request head at most 64 KiB

Limits (said plainly): GET requests still carry data in their URL to an allowed host, so the allowlist is the real
boundary, not the method. Without bubblewrap (resource limits only) there is no network namespace: the proxy
variables are then advice the program may ignore, and the run is reported as "limited (not enforced)". The container
backend gets no network in this mode (fails closed).
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import datetime
import hashlib
import ipaddress
import logging
import os
import re
import shutil
import socket
import ssl
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

ALLOWED_METHODS = ("GET", "HEAD")
HEAD_LIMIT = 64 * 1024
CONNECT_TIMEOUT_S = 20
IDLE_TIMEOUT_S = 120
SOCKET_NAME = "proxy.sock"
CA_NAME = "ca.pem"
RELAY_SCRIPT = Path(__file__).with_name("relay.py")
HOP_HEADERS = {"connection", "keep-alive", "proxy-connection", "proxy-authorization", "proxy-authenticate", "te",
               "trailer", "upgrade", "host"}

# Presets of the allowlist: package registries and documentation sites ("registries" / "docs" = all of a kind)
PRESETS: dict[str, tuple[str, ...]] = {
    "pypi": ("pypi.org", "files.pythonhosted.org"),
    "npm": ("registry.npmjs.org", "registry.yarnpkg.com"),
    "crates": ("crates.io", "index.crates.io", "static.crates.io"),
    "go": ("proxy.golang.org", "sum.golang.org"),
    "maven": ("repo.maven.apache.org", "repo1.maven.org", "plugins.gradle.org", "services.gradle.org"),
    "conda": ("conda.anaconda.org", "repo.anaconda.com"),
    "rubygems": ("rubygems.org", "index.rubygems.org"),
    "nuget": ("api.nuget.org",),
    "python-docs": ("docs.python.org", "peps.python.org"),
    "readthedocs": ("readthedocs.io", "*.readthedocs.io", "readthedocs.org"),
    "mdn": ("developer.mozilla.org",),
    "rust-docs": ("docs.rs", "doc.rust-lang.org"),
    "go-docs": ("pkg.go.dev", "go.dev"),
}
PRESET_GROUPS = {
    "registries": ("pypi", "npm", "crates", "go", "maven", "conda", "rubygems", "nuget"),
    "docs": ("python-docs", "readthedocs", "mdn", "rust-docs", "go-docs"),
}


def allowlist(presets: list[str] | tuple[str, ...] | None, hosts: list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    """The normalised, sorted host allowlist of presets + extra hosts (unknown presets are ignored, with a log)."""
    found: set[str] = set()
    for raw in presets or ():
        name = str(raw or "").strip().lower()
        if not name:
            continue
        members = PRESET_GROUPS.get(name, (name,))
        for member in members:
            if member in PRESETS:
                found.update(PRESETS[member])
            else:
                logger.info("Unknown network preset %r ignored", member)
    for raw in hosts or ():
        host = normalize_host(str(raw or ""))
        if host:
            found.add(host)
    return tuple(sorted(found))


def normalize_host(text: str) -> str:
    """Lower-case host name without scheme, port, path or trailing dot ("" when unusable)."""
    text = text.strip().lower()
    if "://" in text:
        text = urlsplit(text).hostname or ""
    text = text.split("/", 1)[0]
    if text.startswith("[") and "]" in text:
        text = text[1:text.index("]")]
    elif text.count(":") == 1:
        text = text.split(":", 1)[0]
    return text.rstrip(".")


def host_allowed(host: str, hosts: tuple[str, ...]) -> bool:
    host = normalize_host(host)
    if not host:
        return False
    for entry in hosts:
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def public_address(address: str) -> bool:
    """True for an address of the public internet (never this computer, the LAN, link-local or reserved ranges)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast
                                 or ip.is_reserved or ip.is_unspecified)


# --------------------------------------------------------------------------- #
# Certificate authority (TLS inspection of the HTTPS tunnels)
# --------------------------------------------------------------------------- #

def tls_inspection_available() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


class CertificateAuthority:
    """A per-process CA kept in memory; leaf certificates per host are made on demand and cached as SSL contexts."""

    def __init__(self, private_dir: Path):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID

        self._x509, self._hashes, self._serialization, self._ec, self._oid = x509, hashes, serialization, ec, NameOID
        self._private_dir = private_dir
        self._key = ec.generate_private_key(ec.SECP256R1())
        self._leaf_key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.datetime.now(datetime.timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CarlEgid sandbox limited network CA")])
        self._name = name
        self.certificate = (
            x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(self._key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .sign(self._key, hashes.SHA256()))
        self._contexts: dict[str, ssl.SSLContext] = {}
        self._lock = threading.Lock()

    def pem(self) -> bytes:
        return self.certificate.public_bytes(self._serialization.Encoding.PEM)

    def server_context(self, host: str) -> ssl.SSLContext:
        with self._lock:
            found = self._contexts.get(host)
            if found is not None:
                return found
            x509, now = self._x509, datetime.datetime.now(datetime.timezone.utc)
            alternative = x509.IPAddress(ipaddress.ip_address(host)) if _is_ip(host) else x509.DNSName(host)
            leaf = (
                x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(self._oid.COMMON_NAME, host[:64])]))
                .issuer_name(self._name).public_key(self._leaf_key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=7))
                .add_extension(x509.SubjectAlternativeName([alternative]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(self._key, self._hashes.SHA256()))
            serialization = self._serialization
            # load_cert_chain reads files only: written in the private folder (0700, never bound) and removed at once
            handle, path = tempfile.mkstemp(dir=self._private_dir, suffix=".pem")
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(leaf.public_bytes(serialization.Encoding.PEM))
                    stream.write(self._leaf_key.private_bytes(serialization.Encoding.PEM,
                                                              serialization.PrivateFormat.PKCS8,
                                                              serialization.NoEncryption()))
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(path)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(path)
            self._contexts[host] = context
            return context


# --------------------------------------------------------------------------- #
# The proxy
# --------------------------------------------------------------------------- #

class Refused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
REASONS = {400: "Bad Request", 403: "Forbidden", 405: "Method Not Allowed", 502: "Bad Gateway", 504: "Gateway Timeout"}


async def _read_head(reader: asyncio.StreamReader) -> bytes:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=IDLE_TIMEOUT_S)
    except asyncio.LimitOverrunError as exc:
        raise Refused(400, "request head too large") from exc
    except (asyncio.IncompleteReadError, asyncio.TimeoutError) as exc:
        raise Refused(400, "incomplete request") from exc
    if len(head) > HEAD_LIMIT:
        raise Refused(400, "request head too large")
    return head


def parse_head(head: bytes) -> tuple[str, str, str, list[tuple[str, str]]]:
    """(method, target, version, headers) of a request head; Refused(400) when malformed."""
    try:
        text = head.decode("iso-8859-1")
    except UnicodeDecodeError as exc:                     # pragma: no cover - latin-1 decodes every byte
        raise Refused(400, "malformed request") from exc
    if _CONTROL.search(text.replace("\r\n", "")):
        # a bare CR / LF (or another control character) could end the head early at the host and smuggle a second,
        # non-GET request through: only CRLF line ends and horizontal tabs are accepted
        raise Refused(400, "malformed request (control characters)")
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
        raise Refused(400, "malformed request line")
    headers = []
    for line in lines[1:]:
        if not line:
            continue
        name, separator, value = line.partition(":")
        if not separator or not name or name != name.strip():
            raise Refused(400, "malformed header")
        headers.append((name, value.strip()))
    return parts[0].upper(), parts[1], parts[2], headers


def check_request(method: str, headers: list[tuple[str, str]]) -> None:
    """Only GET / HEAD without a body."""
    if method not in ALLOWED_METHODS:
        raise Refused(405, f"method {method} not allowed (the limited network allows GET and HEAD only)")
    for name, value in headers:
        lowered = name.lower()
        if lowered == "transfer-encoding" or (lowered == "content-length" and value.strip() not in ("", "0")):
            raise Refused(400, "a request body is not allowed on the limited network")


def outgoing_head(method: str, path: str, host_header: str, headers: list[tuple[str, str]]) -> bytes:
    kept = [(n, v) for n, v in headers if n.lower() not in HOP_HEADERS]
    lines = [f"{method} {path or '/'} HTTP/1.1", f"Host: {host_header}", *[f"{n}: {v}" for n, v in kept],
             "Connection: close", "", ""]
    return "\r\n".join(lines).encode("iso-8859-1")


class FilteringProxy:
    """One allowlist served on one Unix socket (asyncio, in the hub's thread)."""

    def __init__(self, hosts: tuple[str, ...], socket_path: Path, authority: CertificateAuthority | None,
                 resolver=None, upstream_ssl: ssl.SSLContext | None = None, port_map: dict[int, int] | None = None):
        self.hosts = hosts
        self.socket_path = socket_path
        self.authority = authority
        self._resolver = resolver
        self._upstream_ssl = upstream_ssl
        self._port_map = dict(port_map or {})            # tests: the local stand-ins of ports 80 / 443
        self.server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self.server = await asyncio.start_unix_server(self._handle, path=str(self.socket_path), limit=HEAD_LIMIT)
        os.chmod(self.socket_path, 0o600)

    # The checks ------------------------------------------------------------- #

    def _check_host(self, host: str, port: int, expected_port: int) -> str:
        host = normalize_host(host)
        if port != expected_port:
            raise Refused(403, f"port {port} not allowed (only {expected_port})")
        if not host_allowed(host, self.hosts):
            raise Refused(403, f"host {host or '?'} is not in the allowlist of the limited network")
        return host

    async def _resolve(self, host: str, port: int) -> str:
        """A public address of the host (the one connected to); Refused when it points to this computer or the LAN."""
        if _is_ip(host):
            addresses = [host]
        else:
            resolver = self._resolver or asyncio.get_running_loop().getaddrinfo
            try:
                infos = await asyncio.wait_for(resolver(host, port, type=socket.SOCK_STREAM), timeout=CONNECT_TIMEOUT_S)
            except (OSError, asyncio.TimeoutError) as exc:
                raise Refused(502, f"cannot resolve {host}") from exc
            addresses = [info[4][0] for info in infos]
        if not addresses or not all(public_address(address) for address in addresses):
            raise Refused(403, f"{host} points to a local or private address")
        return addresses[0]

    # Handling --------------------------------------------------------------- #

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await self._serve(reader, writer)
        except Refused as refusal:
            logger.info("Limited network refused: %s", refusal.reason)
            await _reply(writer, refusal.status, refusal.reason)
        except (OSError, ssl.SSLError, asyncio.IncompleteReadError, asyncio.TimeoutError) as exc:
            logger.debug("Limited network connection ended: %s", exc)
        except Exception:                                     # one broken request never stops the proxy
            logger.exception("Limited network proxy error")
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        method, target, _, headers = parse_head(await _read_head(reader))
        if method == "CONNECT":
            host, _, port_text = target.rpartition(":")
            if not host or not port_text.isdigit():
                raise Refused(400, "malformed CONNECT target")
            host = self._check_host(host, int(port_text), 443)
            if self.authority is None:
                raise Refused(403, "HTTPS is refused: TLS inspection needs the optional 'cryptography' package")
            address = await self._resolve(host, 443)
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            await writer.start_tls(self.authority.server_context(host))
            inner_method, inner_target, _, inner_headers = parse_head(await _read_head(reader))
            if not inner_target.startswith("/"):
                raise Refused(400, "malformed request inside the tunnel")
            check_request(inner_method, inner_headers)
            context = self._upstream_ssl or ssl.create_default_context()
            await self._forward(writer, address, 443, host, outgoing_head(inner_method, inner_target, host, inner_headers),
                                context)
            return
        url = urlsplit(target)
        if url.scheme != "http" or not url.hostname:
            raise Refused(400, "only absolute http:// URLs or CONNECT tunnels are accepted by the proxy")
        try:
            port = url.port or 80
        except ValueError as exc:
            raise Refused(400, "malformed port") from exc
        host = self._check_host(url.hostname, port, 80)
        check_request(method, headers)
        address = await self._resolve(host, 80)
        path = url.path or "/"
        if url.query:
            path += "?" + url.query
        await self._forward(writer, address, 80, host, outgoing_head(method, path, host, headers), None)

    async def _forward(self, writer: asyncio.StreamWriter, address: str, port: int, host: str, head: bytes,
                       context: ssl.SSLContext | None) -> None:
        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(address, self._port_map.get(port, port), ssl=context, server_hostname=host if context else None),
                timeout=CONNECT_TIMEOUT_S)
        except asyncio.TimeoutError as exc:
            raise Refused(504, f"{host} did not answer") from exc
        except (OSError, ssl.SSLError) as exc:
            raise Refused(502, f"cannot connect to {host}: {exc}") from exc
        try:
            upstream_writer.write(head)
            await upstream_writer.drain()
            while True:
                data = await asyncio.wait_for(upstream_reader.read(65536), timeout=IDLE_TIMEOUT_S)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
        finally:
            upstream_writer.close()
            with contextlib.suppress(Exception):
                await upstream_writer.wait_closed()


async def _reply(writer: asyncio.StreamWriter, status: int, reason: str) -> None:
    body = f"CarlEgid limited network: {reason}\n".encode("utf-8")
    head = (f"HTTP/1.1 {status} {REASONS.get(status, 'Error')}\r\nContent-Type: text/plain; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode("iso-8859-1")
    with contextlib.suppress(Exception):
        writer.write(head + body)
        await writer.drain()


# --------------------------------------------------------------------------- #
# The hub: one event loop thread per engine, one proxy per allowlist
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Endpoint:
    folder: Path                # bound read-only into the sandbox (the socket and the public CA certificate)
    socket_path: Path
    ca_path: Path | None        # None = no TLS inspection (HTTPS refused)
    hosts: tuple[str, ...]

    def relay_argv(self, python: str) -> list[str]:
        """The command prefix that starts the relay in the sandbox (the command follows)."""
        return [python, "-I", str(RELAY_SCRIPT), str(self.socket_path), str(self.ca_path) if self.ca_path else "-", "--"]


def _runtime_base() -> Path:
    """A short private folder (Unix socket paths are limited to ~100 characters)."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    parent = Path(runtime) if runtime and Path(runtime).is_dir() else Path(tempfile.gettempdir())
    base = Path(tempfile.mkdtemp(prefix=f"carlegid-net-{os.getpid()}-", dir=parent))
    os.chmod(base, 0o700)
    return base


class ProxyHub:
    def __init__(self):
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._endpoints: dict[tuple[str, ...], Endpoint] = {}
        self._proxies: list[FilteringProxy] = []
        self._base: Path | None = None
        self._authority: CertificateAuthority | None = None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None:
            loop = asyncio.new_event_loop()
            ready = threading.Event()

            def run() -> None:
                asyncio.set_event_loop(loop)
                loop.call_soon(ready.set)
                loop.run_forever()

            self._thread = threading.Thread(target=run, name="carlegid-net-proxy", daemon=True)
            self._thread.start()
            ready.wait(10)
            self._loop = loop
            self._base = _runtime_base()
            private = self._base / "private"
            private.mkdir(mode=0o700)
            if tls_inspection_available():
                try:
                    self._authority = CertificateAuthority(private)
                except Exception as exc:                  # fails closed: HTTPS refused
                    logger.warning("Limited network: no TLS inspection (%s): HTTPS will be refused", exc)
            atexit.register(self.close)
        return self._loop

    def endpoint(self, hosts: tuple[str, ...]) -> Endpoint:
        """The proxy of this allowlist (started on first use)."""
        key = tuple(sorted(hosts))
        with self._lock:
            found = self._endpoints.get(key)
            if found is not None and found.socket_path.exists():
                return found
            loop = self._ensure_loop()
            assert self._base is not None
            folder = self._base / hashlib.sha1("\n".join(key).encode("utf-8")).hexdigest()[:10]
            folder.mkdir(mode=0o700, exist_ok=True)
            socket_path = folder / SOCKET_NAME
            with contextlib.suppress(FileNotFoundError):
                socket_path.unlink()
            ca_path = None
            if self._authority is not None:
                ca_path = folder / CA_NAME
                ca_path.write_bytes(self._authority.pem())
            proxy = FilteringProxy(key, socket_path, self._authority)
            asyncio.run_coroutine_threadsafe(proxy.start(), loop).result(timeout=10)
            self._proxies.append(proxy)
            found = Endpoint(folder, socket_path, ca_path, key)
            self._endpoints[key] = found
            return found

    def close(self) -> None:
        with self._lock:
            loop, self._loop = self._loop, None
            if loop is not None:
                for proxy in self._proxies:
                    if proxy.server is not None:
                        loop.call_soon_threadsafe(proxy.server.close)
                loop.call_soon_threadsafe(loop.stop)
            self._proxies, self._endpoints = [], {}
            if self._base is not None:
                shutil.rmtree(self._base, ignore_errors=True)       # CarlEgid's own runtime folder, never user files
                self._base = None
            self._authority = None


_hub = ProxyHub()


def endpoint_for(hosts: tuple[str, ...]) -> Endpoint | None:
    """The running proxy of this allowlist; None when it could not start (the run then gets no network: fail closed)."""
    try:
        return _hub.endpoint(hosts)
    except Exception as exc:
        logger.warning("Limited network proxy not started: %s", exc)
        return None
