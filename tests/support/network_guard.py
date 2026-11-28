"""
The network guard of the test suite (AR-24): the suite runs offline for real, with the standard library only.

Installed for the whole session (collection included) by tests/conftest.py, it wraps the socket module:
  - socket.socket.connect / connect_ex, socket.create_connection: an INET / INET6 connection is allowed only to a
    loopback address (127.0.0.0/8, ::1, localhost) AND a port this test process opened (every successful bind is
    recorded: a test server, an asyncio / uvicorn server, a free port picked for a subprocess server) or registered
    with allow_port() (a server some other process opened for the test). Unix sockets are always allowed;
  - socket.getaddrinfo / gethostbyname / gethostbyname_ex: no name is resolved but localhost (a numeric address is
    not a lookup: the connection check sees it). asyncio resolves and connects through these, so its paths are
    covered too.

A blocked call raises (NetworkBlockedError, a ConnectionRefusedError, or ResolutionBlockedError, a gaierror: the code
under test sees "unreachable") AND is recorded: the test fails at teardown naming itself and the address, even when
the code swallowed the error. So Ollama on 127.0.0.1:11434 is never reached by a test, whether it runs or not.

A test that needs the real network is marked `network`: skipped by default, run with --run-network,
CARLEGID_TESTS_NETWORK=1 or a -m expression naming "network"; the guard is off for it.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import threading

import pytest

MARKER = "network"
MARKER_HELP = ("network: needs the real network (outbound connections, Ollama); skipped by default, run with "
               "--run-network (or -m network, CARLEGID_TESTS_NETWORK=1)")
LOOPBACK_NAMES = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback")


class NetworkBlockedError(ConnectionRefusedError):
    """A connection the network guard refused (the code under test sees an unreachable server)."""


class ResolutionBlockedError(socket.gaierror):
    """A name lookup the network guard refused."""


class _State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.enabled = True
        self.test = "(collection)"
        self.ports: set[int] = set()
        self.violations: list[str] = []


STATE = _State()
_ORIGINAL: dict[str, object] = {}


def allow_port(port: int) -> None:
    """Allows loopback connections to a port another process opened for the test (a spawned server)."""
    with STATE.lock:
        STATE.ports.add(int(port))


_STOPPED: list[socket.socket] = []


def stopped_ollama_url() -> str:
    """
    The Ollama address of the tests' settings: a loopback port held for the session where nothing listens, so every
    call meets a stopped Ollama at once (connection refused, never a violation), whatever runs on this machine.
    """
    if not _STOPPED:
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.bind(("127.0.0.1", 0))                 # bound, never listening: the port is refused, and taken
        _STOPPED.append(holder)
        allow_port(holder.getsockname()[1])
    return f"http://127.0.0.1:{_STOPPED[0].getsockname()[1]}"


def refused_port() -> int:
    """A loopback port where nothing listens, for a test of an unreachable server (connection refused at once)."""
    return int(stopped_ollama_url().rsplit(":", 1)[1])


def refused_url() -> str:
    return stopped_ollama_url()


def is_loopback(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    text = str(host or "").strip().strip("[]").split("%")[0].lower()
    if text in LOOPBACK_NAMES:
        return True
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or bool(mapped and mapped.is_loopback)


def _is_numeric(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]").split("%")[0])
    except ValueError:
        return False
    return True


def _record(what: str) -> str:
    message = (f"network guard: {STATE.test} {what} (the suite is offline: stub it, or mark the test "
               f"'{MARKER}' when it really needs the network)")
    with STATE.lock:
        STATE.violations.append(message)
    return message


def _refusal(family, address) -> str | None:
    """The guard's message when a connection to `address` is not allowed, else None."""
    if not STATE.enabled or family not in (socket.AF_INET, socket.AF_INET6):
        return None
    if not isinstance(address, tuple) or len(address) < 2:
        return None
    host, port = address[0], address[1]
    with STATE.lock:
        allowed = is_loopback(host) and isinstance(port, int) and port in STATE.ports
    return None if allowed else _record(f"tried to connect to {host}:{port}")


def _documentation_address(host) -> bool:
    """192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24: never routed (the "which address is mine" UDP probe)."""
    try:
        address = ipaddress.ip_address(str(host))
    except ValueError:
        return False
    return any(address in ipaddress.ip_network(net) for net in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24"))


def _socket_refusal(sock, address) -> str | None:
    # "connecting" a UDP socket sends no packet; to a documentation address nothing it sends can leave either
    if sock.type == socket.SOCK_DGRAM and isinstance(address, tuple) and address and _documentation_address(address[0]):
        return None
    return _refusal(sock.family, address)


def _connect(self, address):
    message = _socket_refusal(self, address)
    if message:
        raise NetworkBlockedError(message)
    return _ORIGINAL["connect"](self, address)


def _connect_ex(self, address):
    if _socket_refusal(self, address):
        import errno

        return errno.ECONNREFUSED
    return _ORIGINAL["connect_ex"](self, address)


def _bind(self, address):
    result = _ORIGINAL["bind"](self, address)
    if self.family in (socket.AF_INET, socket.AF_INET6):
        try:
            port = self.getsockname()[1]
        except OSError:
            port = None
        if port:
            allow_port(port)
    return result


def _own_name() -> str:
    try:
        return socket.gethostname().lower()
    except OSError:
        return ""


def _lookup_refusal(host) -> str | None:
    if not STATE.enabled or host is None:
        return None
    text = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
    if not text or is_loopback(text) or _is_numeric(text) or text.lower() == _own_name():
        return None                                   # this computer's own name is resolved locally (/etc/hosts)
    return _record(f"tried to resolve {text!r}")


def _getaddrinfo(host, port, *args, **kwargs):
    message = _lookup_refusal(host)
    if message:
        raise ResolutionBlockedError(socket.EAI_NONAME, message)
    return _ORIGINAL["getaddrinfo"](host, port, *args, **kwargs)


def _gethostbyname(host):
    message = _lookup_refusal(host)
    if message:
        raise ResolutionBlockedError(socket.EAI_NONAME, message)
    return _ORIGINAL["gethostbyname"](host)


def _gethostbyname_ex(host):
    message = _lookup_refusal(host)
    if message:
        raise ResolutionBlockedError(socket.EAI_NONAME, message)
    return _ORIGINAL["gethostbyname_ex"](host)


def _create_connection(address, *args, **kwargs):
    host = address[0] if isinstance(address, tuple) and address else None
    if isinstance(host, str) and not _is_numeric(host) and not is_loopback(host):
        message = _lookup_refusal(host)
        if message:
            raise NetworkBlockedError(message)
    return _ORIGINAL["create_connection"](address, *args, **kwargs)


def _block_native_clients() -> None:
    """
    The clients that do not go through Python's socket module (ddgs: a Rust HTTP client) are refused where they
    start: a search there would reach the internet unseen by the wrappers above.
    """
    import importlib.util

    if importlib.util.find_spec("ddgs") is None:
        return
    import ddgs

    original = ddgs.DDGS.__init__

    def guarded(self, *args, **kwargs):
        if STATE.enabled:
            raise NetworkBlockedError(_record("tried to search the web with ddgs"))
        original(self, *args, **kwargs)

    ddgs.DDGS.__init__ = guarded


def install() -> None:
    """Wraps the socket module (idempotent)."""
    if _ORIGINAL:
        return
    _block_native_clients()
    for name, wrapper in (("connect", _connect), ("connect_ex", _connect_ex), ("bind", _bind)):
        _ORIGINAL[name] = getattr(socket.socket, name)
        setattr(socket.socket, name, wrapper)
    for name, wrapper in (("getaddrinfo", _getaddrinfo), ("gethostbyname", _gethostbyname),
                          ("gethostbyname_ex", _gethostbyname_ex), ("create_connection", _create_connection)):
        _ORIGINAL[name] = getattr(socket, name)
        setattr(socket, name, wrapper)


def uninstall() -> None:
    for name in ("connect", "connect_ex", "bind"):
        if name in _ORIGINAL:
            setattr(socket.socket, name, _ORIGINAL.pop(name))
    for name in list(_ORIGINAL):
        setattr(socket, name, _ORIGINAL.pop(name))


def run_network(config) -> bool:
    try:
        option = bool(config.getoption("--run-network"))
    except ValueError:                                  # the option is not registered (the plugin used alone)
        option = False
    return (option or os.environ.get("CARLEGID_TESTS_NETWORK", "") == "1"
            or MARKER in str(config.getoption("-m") or ""))


# --------------------------------------------------------------------------- #
# pytest plugin (registered by tests/conftest.py; usable alone with -p tests.support.network_guard)
# --------------------------------------------------------------------------- #

def pytest_configure(config):
    if not any(line.startswith(f"{MARKER}:") for line in config.getini("markers")):
        config.addinivalue_line("markers", MARKER_HELP)
    install()


def pytest_unconfigure(config):
    uninstall()


def pytest_collection_modifyitems(config, items):
    if run_network(config):
        return
    skip = pytest.mark.skip(reason="needs the network: run with --run-network (or -m network, CARLEGID_TESTS_NETWORK=1)")
    for item in items:
        if item.get_closest_marker(MARKER) is not None:
            item.add_marker(skip)


PUBLIC_ADDRESS = "93.184.216.34"                    # a public address: what public_dns resolves every name to


@pytest.fixture()
def public_dns(monkeypatch):
    """
    For a test whose HTTP is stubbed but whose code checks that a site is public first (url_guard, resolve_public_url):
    every name resolves to PUBLIC_ADDRESS without a lookup. A real connection to it is still refused by the guard.
    """
    real = socket.getaddrinfo

    def resolve(host, port, family=0, type=0, proto=0, flags=0):
        text = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host or "")
        if not text or is_loopback(text) or _is_numeric(text) or text.lower() == _own_name():
            return real(host, port, family, type, proto, flags)
        number = int(port) if str(port).isdigit() else 0
        return [(socket.AF_INET, type or socket.SOCK_STREAM, proto or socket.IPPROTO_TCP, "", (PUBLIC_ADDRESS, number))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    return PUBLIC_ADDRESS


_START = pytest.StashKey[int]()                     # the violations recorded before the test


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Names the test in the guard's messages before any of its fixtures runs (they are checked too)."""
    with STATE.lock:
        item.stash[_START] = len(STATE.violations)
        STATE.test = item.nodeid
        STATE.enabled = item.get_closest_marker(MARKER) is None


@pytest.fixture(autouse=True)
def _network_guard(request):
    """Fails the test (at teardown, naming it and the address) when it or its fixtures tried to reach the network."""
    yield
    with STATE.lock:
        found = STATE.violations[request.node.stash.get(_START, len(STATE.violations)):]
        STATE.test, STATE.enabled = "(between tests)", True
    if found:
        pytest.fail("\n".join(dict.fromkeys(found)), pytrace=False)
