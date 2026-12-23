"""
Static server of the CarlEgid interface (separate from the engine).

Serves the files of this folder and a dynamic file /runtime-config.json with
the address of the engine, built with the same host name used by the browser:
this way it works both from this computer (127.0.0.1) and from the other devices
of the network (e.g. https://192.168.1.10:8781 -> engine https://192.168.1.10:8780).

With server.lan_access in config/settings.yaml it listens on the whole local network
(IPv4 only, private addresses only) and, with server.https, it uses the certificate
created by the engine in data/tls/ (python -m engine.core.platform.tls).

DNS rebinding (server.interface_host_check, on by default): the Host header must be an address, a loopback name,
this computer's host name (also as name.local) or one of server.allowed_hosts, as on the engine. A web page whose
own name was made to point to this computer sends its own name as Host and is refused (421).

Caching (an update of the interface is always seen at the next load):
  - HTTP/1.1 with keep-alive: the ~50 modules of the interface reuse a few connections;
  - app files (HTML, JS, CSS, ...): "Cache-Control: no-cache" + ETag/Last-Modified, so the browser
    revalidates every time and gets a cheap 304 when nothing changed;
  - vendor libraries: index.html is served with "?v=<content hash>" appended to every vendor/ URL,
    and a versioned URL is cached for a year (immutable): a new library file gets a new URL;
  - text files are gzip-compressed when the browser accepts it;
  - index.html lists the static import graph of js/main.js as <link rel="modulepreload">, so the
    browser fetches the modules in parallel instead of discovering them one level at a time.

Start:
    python interface/serve_interface.py
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import socket
import ssl
import sys
import threading
from email.utils import formatdate, parsedate_to_datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import yaml

INTERFACE_DIR = Path(__file__).resolve().parent
if str(INTERFACE_DIR) not in sys.path:               # loaded by path (tests, launchers): its sibling module
    sys.path.insert(0, str(INTERFACE_DIR))
from interface_network import VPN_ACCESS, container_kit_file, host_allowed, is_local_network, is_vpn_peer  # noqa: E402
import pwa_manifest  # noqa: E402
PROJECT_DIR = INTERFACE_DIR.parent
# Same configuration file as the engine (CARLEGID_CONFIG overrides it, e.g. for a staging copy)
CONFIG_FILE = Path(os.environ.get("CARLEGID_CONFIG") or PROJECT_DIR / "config" / "settings.yaml")

LONG_CACHE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
GZIP_MIN_BYTES = 1024
COMPRESSIBLE = {".html", ".js", ".mjs", ".css", ".json", ".svg", ".webmanifest", ".txt", ".map", ".xml"}
CONTENT_TYPES = {
    ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
    ".json": "application/json", ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml", ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf",
}
# vendor/... URLs inside index.html (attributes and the JSON list of the libraries loaded on demand)
VENDOR_URL = re.compile(r"""(?P<quote>["'])(?P<path>vendor/[^"'?#\s]+)(?P=quote)""")
# Static imports: import x from "./a.js"; import "./a.js"; export { x } from "./a.js" (also on several lines)
STATIC_IMPORT = re.compile(r"""(?:^|[;\n}])\s*(?:import|export)\s*(?:[^'";]*?\sfrom\s*)?["'](\.{1,2}/[^"']+\.js)["']""")
PRELOAD_MARKER = "<!-- modulepreload -->"
# Vendored files kept once in the project and served here too, never in index.html (F063: the three.js of the
# artifacts' libraries, loaded only when the Entity's living form is shown, js/components/entity_form3d.js)
SHARED_VENDOR = {"/vendor/three.min.js": PROJECT_DIR / "engine" / "assistant" / "artifacts" / "kinds" / "vendor"
                 / "three-0.187.0.min.js"}
# Sent with every file: no MIME sniffing, and no other site may show the interface in a frame (a page on the network
# could otherwise lay an invisible CarlEgid over its own buttons and make the user click "Allow" in a permission
# dialog). The IDE plugins open the interface as a top-level page, never in a frame.
# The policy of every page (security review gap #3, 2026-11-28): scripts only from this server, plus the exact inline
# scripts of the page by their SHA-256 (page_policy), no plugins, no <base> or form to another place, never framed.
# An injected <script> or an inline handler never runs, even if markup got past DOMPurify. The other directives (the
# engine's address, frames of the artifacts and the avatar, images) stay open: they vary with the address in use.
BASE_POLICY = "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": f"script-src 'self'; {BASE_POLICY}",
    "Referrer-Policy": "same-origin",
}
INLINE_SCRIPT = re.compile(rb"<script(?P<attributes>[^>]*)>(?P<code>.*?)</script>", re.DOTALL | re.IGNORECASE)
_PAGE_POLICIES: dict[str, str] = {}


def page_policy(body: bytes, etag: str = "") -> str:
    """The Content-Security-Policy of an HTML page: script-src 'self' and the hash of each inline script it holds."""
    if etag and etag in _PAGE_POLICIES:
        return _PAGE_POLICIES[etag]
    import base64

    hashes = []
    for match in INLINE_SCRIPT.finditer(body):
        attributes = match.group("attributes").lower()
        if b"src=" in attributes or (b"type=" in attributes and b"javascript" not in attributes
                                      and b"module" not in attributes):
            continue                                    # an external file, or data (application/json) never run
        digest = base64.b64encode(hashlib.sha256(match.group("code")).digest()).decode()
        hashes.append(f"'sha256-{digest}'")
    policy = f"script-src 'self'{''.join(' ' + h for h in hashes)}; {BASE_POLICY}"
    if etag:
        _PAGE_POLICIES[etag] = policy
    return policy


# Forwarding to the engine (server.single_address): headers of one hop only, never passed on; the engine's own
# request timeout bounds a forwarded answer (a long stream sends its heartbeats well within it)
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
               "transfer-encoding", "upgrade", "host", "x-forwarded-for", "x-forwarded-proto", "forwarded", "x-real-ip"}
PROXY_TIMEOUT_S = 900
def _merged(base: dict, overlay: dict) -> dict:
    """Deep merge as the engine's (engine/core/settings/config_files.merge_config): mappings key by key, any other
    value of the overlay replaces the base."""
    merged = dict(base)
    for key, value in (overlay or {}).items():
        merged[key] = _merged(merged[key], value) if isinstance(value, dict) and isinstance(merged.get(key), dict) \
            else value
    return merged


def load_settings() -> dict:
    """settings.yaml with its local overlay merged over it, as the engine reads them (live 2026-11-06: lan_access in
    settings.local.yaml opened the engine to the network but this server stayed on 127.0.0.1)."""
    settings = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    local = Path(os.path.expanduser(os.environ.get("CARLEGID_LOCAL_CONFIG") or "")) \
        if os.environ.get("CARLEGID_LOCAL_CONFIG") else CONFIG_FILE.with_name(f"{CONFIG_FILE.stem}.local{CONFIG_FILE.suffix}")
    if local.is_file():
        overlay = yaml.safe_load(local.read_text(encoding="utf-8")) or {}
        if isinstance(overlay, dict):
            settings = _merged(settings, overlay)
    return settings


def data_dir(settings: dict) -> Path:
    raw = Path((settings.get("paths") or {}).get("data_dir", "data")).expanduser()
    return raw if raw.is_absolute() else PROJECT_DIR / raw


# ---------------------------------------------------------------------------
# Cached file data (content, compressed content, validators)
# ---------------------------------------------------------------------------

class _FileCache:
    """Small in-memory cache keyed by (path, mtime, size): files are read and compressed once per version."""

    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.Lock()
        self._entries: dict[Path, tuple[tuple, dict]] = {}
        self._hashes: dict[Path, tuple[tuple, str]] = {}

    @staticmethod
    def _stamp(path: Path) -> tuple:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size

    def content_hash(self, path: Path) -> str:
        """Short hash of a file (the version used in the vendor URLs)."""
        stamp = self._stamp(path)
        with self._lock:
            cached = self._hashes.get(path)
            if cached and cached[0] == stamp:
                return cached[1]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        with self._lock:
            self._hashes[path] = (stamp, digest)
        return digest

    def entry(self, path: Path, build=None) -> dict:
        """{'body', 'gzip' (or None), 'etag', 'mtime'} of a file; `build(raw) -> bytes` transforms it (index.html)."""
        stamp = self._stamp(path)
        if build is not None:
            stamp = stamp + (self._graph_stamp(),)
        with self._lock:
            cached = self._entries.get(path)
            if cached and cached[0] == stamp:
                return cached[1]
        raw = path.read_bytes()
        body = build(raw) if build is not None else raw
        compressed = None
        if path.suffix.lower() in COMPRESSIBLE and len(body) >= GZIP_MIN_BYTES:
            compressed = gzip.compress(body, compresslevel=6, mtime=0)
            if len(compressed) >= len(body):
                compressed = None
        etag = hashlib.sha256(body).hexdigest()[:20] if build is not None else f"{stamp[1]:x}-{stamp[0]:x}"
        entry = {"body": body, "gzip": compressed, "etag": etag, "mtime": stamp[0] / 1e9}
        with self._lock:
            self._entries[path] = (stamp, entry)
        return entry

    def _graph_stamp(self) -> tuple:
        """Changes when any JS module or vendor file changes (index.html depends on them)."""
        stamps = []
        for folder in ("js", "vendor"):
            for item in sorted((self.root / folder).rglob("*.js")):
                try:
                    stat = item.stat()
                except OSError:
                    continue
                stamps.append((str(item), stat.st_mtime_ns, stat.st_size))
        return tuple(stamps)

    # ------------------------------------------------------------------ index.html

    def build_index(self, raw: bytes) -> bytes:
        html = raw.decode("utf-8")

        def versioned(match: re.Match) -> str:
            target = self.root / match.group("path")
            if not target.is_file():
                return match.group(0)
            return f"{match.group('quote')}{match.group('path')}?v={self.content_hash(target)}{match.group('quote')}"

        html = VENDOR_URL.sub(versioned, html)
        modules = module_graph(self.root, "js/main.js")
        preload = "\n".join(f'  <link rel="modulepreload" href="{module}">' for module in modules)
        if PRELOAD_MARKER in html:
            html = html.replace(PRELOAD_MARKER, preload.strip(), 1)
        elif "</head>" in html:
            html = html.replace("</head>", f"{preload}\n</head>", 1)
        return html.encode("utf-8")


def module_graph(root: Path, entry: str) -> list[str]:
    """Static import graph of an ES module (relative imports only), entry first, as URL paths."""
    seen: list[str] = []
    queue = [entry]
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        path = root / current
        if not path.is_file():
            continue
        seen.append(current)
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)        # imports mentioned in block comments
        base = Path(current).parent
        for target in STATIC_IMPORT.findall(source):
            resolved = (root / base / target).resolve()
            try:
                relative = resolved.relative_to(root.resolve()).as_posix()
            except ValueError:
                continue
            if relative not in seen:
                queue.append(relative)
    return seen


# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------

class InterfaceRequestHandler(SimpleHTTPRequestHandler):
    """Static files + runtime configuration (HTTP/1.1, conditional requests, gzip)."""

    protocol_version = "HTTP/1.1"
    timeout = 30                      # an idle keep-alive connection is closed after 30 s (frees its thread)
    file_cache: _FileCache | None = None

    def __init__(self, *args, engine_port: int, scheme: str, host_check: bool = True, extra_host_names=(),
                 single_address: bool = False, artifacts_port: int = 0, share_target: bool = False, **kwargs):
        self.engine_port = engine_port
        self.share_target = share_target                # interface.share_target: the manifest's share_target (RG-11)
        self.artifacts_port = artifacts_port            # server.artifacts_port: the artifact pages' own origin (0 = off)
        self.scheme = scheme
        self.single_address = single_address            # server.single_address: /api/ forwarded to the engine
        self.host_check = host_check                    # server.interface_host_check
        self.extra_host_names = tuple(extra_host_names)  # server.allowed_hosts
        super().__init__(*args, directory=str(INTERFACE_DIR), **kwargs)

    def engine_url(self, port: int | None = None) -> str:
        """Address of the engine (or of its `port`) with the same host name the browser used to open the interface."""
        host = (self.headers.get("Host") or "127.0.0.1").strip()
        hostname = host[:host.index("]") + 1] if host.startswith("[") else host.split(":")[0]
        return f"{self.scheme}://{hostname or '127.0.0.1'}:{port or self.engine_port}"

    def artifacts_url(self) -> str:
        """The artifacts origin (docs/ARTIFACTS.md §2): the engine's second port at this host name, also in single-address
        mode (a page must be another origin than the interface); "" when it is off."""
        return self.engine_url(self.artifacts_port) if self.artifacts_port else ""

    def origin(self) -> str:
        """This server's own address as the browser opened it (scheme, host and port of the page)."""
        return f"{self.scheme}://{(self.headers.get('Host') or '127.0.0.1').strip()}"

    def do_GET(self):
        if self._forwarded():
            return
        self._serve(head_only=False)

    def do_HEAD(self):
        if self._forwarded():
            return
        self._serve(head_only=True)

    def do_POST(self):
        if self.command == "POST" and urlsplit(self.path).path == pwa_manifest.SHARE_PATH:
            self._share_without_worker()
            return
        self._forwarded() or self.send_error(405)

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_POST

    # One address (server.single_address, 2026-11-06: a phone accepted the page's certificate, not the engine's, and
    # went round in circles): /api/ and /a/ forwarded to the engine with the device's address in X-Forwarded-For (trusted only
    # from this computer, engine/app/main.py); the client's own never passed on; the wake word's WebSocket direct.

    def _forwarded(self) -> bool:
        """True when the request was the engine's and has been forwarded (or refused); False: a file of the page."""
        path = urlsplit(self.path).path
        single = self.single_address and path.startswith(("/api/", "/a/"))   # /a/: artifacts
        if not (single or container_kit_file(self.command, path)):   # the container kit's files: from this origin too
            return False
        if self._allowed():
            self._proxy(forwarded=single)
        return True

    def _share_without_worker(self) -> None:
        """A share that reached this server: the page's service worker was not there to keep it (pwa_manifest.py). Its
        body is read and dropped (never kept), and the page says so (#/share/unavailable)."""
        if not self._allowed():
            return
        length = int(self.headers.get("Content-Length") or 0)
        if 0 < length <= pwa_manifest.DRAINED_BYTES:
            while length > 0 and (chunk := self.rfile.read(min(length, 65536))):
                length -= len(chunk)
        else:
            self.close_connection = True
        self.send_response(303)
        self.send_header("Location", pwa_manifest.SHARE_UNAVAILABLE)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _allowed(self) -> bool:
        try:
            server_address = self.connection.getsockname()[0]       # the VPN address a VPN peer reached us at
        except (OSError, AttributeError, IndexError):
            server_address = None
        if not (is_local_network(self.client_address[0]) or is_vpn_peer(self.client_address[0], server_address)):
            self.send_error(403, "CarlEgid accepts connections only from the local network")
            return False
        if self.host_check and not host_allowed(self.headers.get("Host"), self.extra_host_names):
            # 421 Misdirected Request: this server does not answer for that name (DNS rebinding)
            self.send_error(421, "CarlEgid answers only at the addresses of this computer (server.allowed_hosts)")
            return False
        return True

    def _from_sandbox(self) -> bool:
        """A loopback client shut in CarlEgid's sandbox (engine/security/auth/peer_sandbox.py): never forwarded as
        this computer's user (security review gap #1). The whole computer is looked at: the sandboxes are the engine's
        children, not this server's. Only for forwarded requests (server.single_address), once per connection."""
        import importlib.util

        if getattr(self, "_sandbox_verdict", None) is None:
            spec = importlib.util.spec_from_file_location("carlegid_peer_sandbox",
                                                          PROJECT_DIR / "engine" / "security" / "auth" / "peer_sandbox.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            server = self.connection.getsockname()
            self._sandbox_verdict = module.sandboxed(self.client_address[:2], server[:2])
        return self._sandbox_verdict

    def _proxy(self, forwarded: bool = True) -> None:
        import http.client

        if self._from_sandbox():
            self.send_error(403, "A sandboxed program cannot reach CarlEgid's engine")
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length > 0 else None
        if self.scheme == "https":
            connection = http.client.HTTPSConnection("127.0.0.1", self.engine_port, timeout=PROXY_TIMEOUT_S,
                                                     context=ssl._create_unverified_context())   # our own engine
        else:
            connection = http.client.HTTPConnection("127.0.0.1", self.engine_port, timeout=PROXY_TIMEOUT_S)
        headers = {name: value for name, value in self.headers.items() if name.lower() not in HOP_HEADERS}
        headers["Host"] = self.headers.get("Host") or "127.0.0.1"
        if forwarded:         # the engine trusts them from this server only with server.single_address
            headers["X-Forwarded-For"] = self.client_address[0]   # replaced, never appended: the device's own address
            headers["X-Forwarded-Proto"] = self.scheme
        try:
            connection.request(self.command, self.path, body=body, headers=headers)
            response = connection.getresponse()
        except OSError as exc:
            connection.close()
            self.send_error(502, f"CarlEgid's engine is not answering: {exc}")
            return
        streamed = response.getheader("Content-Length") is None   # an event stream: passed on as it comes
        self.send_response(response.status, response.reason)
        for name, value in response.getheaders():
            if name.lower() in HOP_HEADERS or (streamed and name.lower() == "content-length"):
                continue
            self.send_header(name, value)
        if streamed:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        try:
            while self.command != "HEAD" and (chunk := response.read1(65536)):
                self.wfile.write(chunk)
                self.wfile.flush()
        except OSError:
            pass                                                  # the browser closed it (a stopped answer)
        finally:
            response.close()
            connection.close()

    # ------------------------------------------------------------------

    def _cache(self) -> _FileCache:
        cls = type(self)
        if cls.file_cache is None or cls.file_cache.root != Path(self.directory):
            cls.file_cache = _FileCache(Path(self.directory))
        return cls.file_cache

    def _serve(self, head_only: bool) -> None:
        if not self._allowed():
            return
        parts = urlsplit(self.path)
        if parts.path == "/runtime-config.json":
            body = json.dumps({"engine_url": self.origin() if self.single_address else self.engine_url(),
                               "engine_direct_url": self.engine_url(), "artifacts_url": self.artifacts_url(),
                               "share_target": self.share_target}).encode()
            self._send(200, body, "application/json", {"Cache-Control": "no-store"}, head_only)
            return
        if parts.path == "/manifest.webmanifest":     # shortcuts in the browser's language, the share target when on
            body = pwa_manifest.manifest(self.share_target, self.headers.get("Accept-Language"))
            self._send(200, body, CONTENT_TYPES[".webmanifest"], {"Cache-Control": "no-cache", "Vary": "Accept-Language"},
                       head_only)
            return
        path = SHARED_VENDOR.get(parts.path) or Path(self.translate_path(parts.path))
        if path.is_dir():
            if not parts.path.endswith("/"):
                self.send_response(301)
                self.send_header("Location", parts.path + "/" + (f"?{parts.query}" if parts.query else ""))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            path = path / "index.html"
        if not path.is_file():
            self.send_error(404, "File not found")
            return
        cache = self._cache()
        try:
            is_index = path.name == "index.html" and path.parent == Path(self.directory)
            entry = cache.entry(path, cache.build_index if is_index else None)
        except OSError:
            self.send_error(404, "File not found")
            return

        cache_control = REVALIDATE
        version = parse_qs(parts.query).get("v", [None])[0]
        relative = unquote(parts.path).lstrip("/")
        if version and relative.startswith("vendor/") and version == cache.content_hash(path):
            cache_control = LONG_CACHE                  # versioned URL: the content never changes
        use_gzip = entry["gzip"] is not None and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
        etag = f'"{entry["etag"]}{"-gz" if use_gzip else ""}"'
        headers = {
            "Cache-Control": cache_control, "ETag": etag,
            "Last-Modified": formatdate(entry["mtime"], usegmt=True),
        }
        if path.suffix == ".html":
            headers["Content-Security-Policy"] = page_policy(entry["body"], entry["etag"])
        if entry["gzip"] is not None:
            headers["Vary"] = "Accept-Encoding"
        if self._not_modified(etag, entry["mtime"]):
            self.send_response(304)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            return
        if use_gzip:
            headers["Content-Encoding"] = "gzip"
        body = entry["gzip"] if use_gzip else entry["body"]
        self._send(200, body, self._content_type(path), headers, head_only)

    def _not_modified(self, etag: str, mtime: float) -> bool:
        candidates = self.headers.get("If-None-Match")
        if candidates is not None:
            tags = {tag.strip().removeprefix("W/") for tag in candidates.split(",")}
            return etag in tags or "*" in tags
        since = self.headers.get("If-Modified-Since")
        if since:
            try:
                return int(mtime) <= parsedate_to_datetime(since).timestamp()
            except (TypeError, ValueError, OverflowError):
                return False
        return False

    def _content_type(self, path: Path) -> str:
        return CONTENT_TYPES.get(path.suffix.lower()) or self.guess_type(str(path))

    def _send(self, status: int, body: bytes, content_type: str, headers: dict, head_only: bool) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in {**SECURITY_HEADERS, **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def log_message(self, format, *args):  # silent: the useful log is the one of the engine
        pass


class InterfaceServer(ThreadingHTTPServer):
    daemon_threads = True             # open keep-alive connections do not block the shutdown
    tls_context: ssl.SSLContext | None = None       # HTTPS: each connection wrapped in get_request

    def get_request(self):
        """A connection, in TLS over HTTPS; http:// at the HTTPS port (live 2026-11-06: an old bookmark, "non riesco
        ad accedere") gets a redirect to https:// instead of a silent TLS error. Handshake in the request thread."""
        connection, address = self.socket.accept()
        if self.tls_context is None:
            return connection, address
        try:
            connection.settimeout(PLAIN_PEEK_S)
            first = connection.recv(1, socket.MSG_PEEK)
        except OSError:
            first = b""
        finally:
            connection.settimeout(None)
        if first and first != b"\x16":                  # not a TLS ClientHello: a plain HTTP request
            _redirect_to_https(connection)
            raise OSError("plain HTTP at the HTTPS port: redirected")    # the server drops this connection
        return self.tls_context.wrap_socket(connection, server_side=True, do_handshake_on_connect=False), address


PLAIN_PEEK_S = 2.0


def _redirect_to_https(connection) -> None:
    """Answers a plain HTTP request with a 301 to the same host and path over https, then closes it."""
    try:
        connection.settimeout(PLAIN_PEEK_S)
        head = connection.recv(8192).decode("latin-1", "replace")
        line, _, rest = head.partition("\r\n")
        path = line.split(" ")[1] if len(line.split(" ")) >= 2 and line.split(" ")[1].startswith("/") else "/"
        host = next((value.strip() for name, _, value in (item.partition(":") for item in rest.split("\r\n"))
                     if name.strip().lower() == "host" and value.strip()), "127.0.0.1")
        if not host_allowed(host):
            host = "127.0.0.1"
        connection.sendall((f"HTTP/1.1 301 Moved Permanently\r\nLocation: https://{host}{path}\r\n"
                            "Content-Length: 0\r\nConnection: close\r\n\r\n").encode("latin-1"))
    except OSError:
        pass
    finally:
        connection.close()


def main() -> None:
    settings = load_settings()
    server_settings = settings.get("server") or {}
    lan_access = bool(server_settings.get("lan_access", False))
    VPN_ACCESS["enabled"] = bool(server_settings.get("vpn_access", True))
    use_tls = lan_access and bool(server_settings.get("https", True))
    host = "0.0.0.0" if lan_access else server_settings.get("engine_host", "127.0.0.1")
    port = int(server_settings.get("interface_port", 8781))
    scheme = "https" if use_tls else "http"
    handler = partial(InterfaceRequestHandler, engine_port=int(server_settings.get("engine_port", 8780)), scheme=scheme,
                      host_check=bool(server_settings.get("interface_host_check", True)),
                      extra_host_names=tuple(server_settings.get("allowed_hosts") or ()),
                      single_address=bool(server_settings.get("single_address", False)),
                      artifacts_port=int(server_settings.get("artifacts_port", 8782) or 0),
                      share_target=pwa_manifest.share_target_on(settings))
    server = InterfaceServer((host, port), handler)
    if use_tls:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_folder = data_dir(settings) / "tls"
        tls.load_cert_chain(tls_folder / "certificate.pem", tls_folder / "private_key.pem")
        # each connection wrapped in get_request (a plain http:// request redirected); handshake in its thread
        server.tls_context = tls
    print(f"CarlEgid interface on {scheme}://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
