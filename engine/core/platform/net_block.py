"""
The WEB button: a user blocks the Internet for HIS CarlEgid (the owner, 2026-11-08: "un bottone che se premuto diventa
rosso e blocca qualunque accesso alla rete", "solo per chi lo preme", "il carlegid attivo per quell'utente non per il
sistema carlegid assoluto"). Red until that user presses it again, also after a restart.

  whose work   acting_for(user) marks the current task (a ContextVar, inherited by the tasks it starts): the chat
               runner for each turn (its user; a turn without one is the framework owner's), a model download
               (its user). Work nobody marked (the engine's start, the model catalogue, another user's
               turns) is never blocked by someone's button.
  what         for a blocked user's work: every socket connection to a host outside this computer and the home network,
               and every name lookup of such a host, fails (NetworkBlocked: the code sees an unreachable server); this
               computer (Ollama, ComfyUI) and the home network (Home Assistant, the cameras) stay reachable
               (net_activity.is_local). The tools and the sandbox ask blocked_for(user) themselves (engine/agents/loop/
               tools.py NET_GROUPS, engine/sandbox/core/plan.py): a web or MCP tool is neither offered nor run
               (web_search has its own native client, out of the sockets' reach), a sandboxed program gets no network.
  open ones    a connection to the Internet opened for a user's work is his (registered at connect, weakly): when he
               presses the button it is shut down at once (a read waiting on it wakes up with the end of the stream), in
               this process and in CarlEgid's others at their next look at the saved state; every send / receive on
               it asks again (owner's report 2026-11-08: an open connection kept transmitting after the block)
  seen         every refusal is remembered with where it was going and what it was about to send
               (net_attempts.py), and the WEB button shows it to the user at once; a program his work starts is refused
               BEFORE it runs when its command line goes online (net_argv.py: curl, git push, pip install, ffmpeg given a
               URL...), so it never reaches the network namespace of the sandbox with a secret in its arguments.
  told         never an error: the refusals, the turn note and the socket error's text tell the model to say plainly
               that this needs the Internet, that the user blocked it, and that the red WEB button unblocks it.
  stored       <data_dir>/network_block.json {"users": [...]} (0600, written atomically), read again when its
               modification time changes (one stat at most every RECHECK_S seconds, so CarlEgid's other processes
               follow a press at once).
Nothing of the engine is imported here (engine.core stays at the bottom).
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import weakref
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from engine.core.platform import net_attempts
from engine.core.platform.net_activity import is_local

FILE_NAME = "network_block.json"
RECHECK_S = 1.0
OWNER = "\x00owner"                     # acting_for(None): a turn without a user is the framework owner's

_acting: ContextVar[str | None] = ContextVar("carlegid_net_user", default=None)
_lock = threading.Lock()
_state = {"path": None, "users": frozenset(), "mtime": None, "checked": 0.0, "owner": "", "refused": 0}
_installed = False
_open: "weakref.WeakKeyDictionary[socket.socket, tuple]" = weakref.WeakKeyDictionary()  # socket -> (user, host, port)
_open_lock = threading.Lock()


class NetworkBlocked(ConnectionRefusedError):
    """A connection to the Internet refused because the user whose work it is pressed the WEB button."""


class LookupBlocked(socket.gaierror):
    """A name lookup of an Internet host refused for the same reason."""


# -- the state ---------------------------------------------------------------------------------------------------

def configure(data_dir: str | os.PathLike | None, owner_id: str = "") -> None:
    """Where the state lives (the engine's data folder) and who the framework owner is (a turn without a user)."""
    with _lock:
        _state.update(path=Path(data_dir) / FILE_NAME if data_dir else None, mtime=None, checked=0.0,
                      users=frozenset(), owner=str(owner_id or ""))
    net_attempts.configure(data_dir)                     # what the button stops is remembered beside its state


def _users() -> frozenset[str]:
    before = _state["users"]
    users = _read_users()
    if users - before:                                  # pressed meanwhile (here or in another CarlEgid process)
        cut(users - before)
    return users


def _read_users() -> frozenset[str]:
    now = time.monotonic()
    with _lock:
        path = _state["path"]
        if path is None or now - _state["checked"] < RECHECK_S:
            return _state["users"]
        _state["checked"] = now
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            _state.update(users=frozenset(), mtime=None)
            return _state["users"]
        if mtime != _state["mtime"]:
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                _state["users"] = frozenset(str(item) for item in saved.get("users") or [] if item)
            except (OSError, ValueError, AttributeError):
                _state["users"] = frozenset()               # unreadable: open, as before the button existed
            _state["mtime"] = mtime
        return _state["users"]


def _who(user_id: str | None) -> str:
    return str(user_id) if user_id else (_state["owner"] or OWNER)


def user_key(user_id: str | None) -> str:
    """The key of a user in the button's state and in the attempts it stopped (None: the framework owner)."""
    return _who(user_id)


def blocked_for(user_id: str | None) -> bool:
    """Did this user (None: the framework owner) block the Internet for his CarlEgid?"""
    return _who(user_id) in _users()


def set_blocked(user_id: str | None, on: bool) -> bool:
    """Press the button: saved at once (atomic, 0600), applied in every CarlEgid process. Returns the new state."""
    who = _who(user_id)
    with _lock:
        path = _state["path"]
    if path is None:
        raise RuntimeError("network block not configured")
    users = set(_users_fresh(path))
    (users.add if on else users.discard)(who)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"users": sorted(users)}), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    with _lock:
        _state.update(users=frozenset(users), mtime=path.stat().st_mtime_ns, checked=time.monotonic())
    if on:
        cut({who})                                       # his connections already open: shut down now
    return who in users


def cut(users: set[str] | frozenset[str]) -> int:
    """Shut down the open Internet connections of these users' work; the number shut down."""
    with _open_lock:
        theirs = [sock for sock, (who, *_where) in list(_open.items()) if who in users]
    count = 0
    for sock in theirs:
        try:
            sock.shutdown(socket.SHUT_RDWR)
            count += 1
        except OSError:                                  # already closed
            pass
    return count


def _users_fresh(path: Path) -> frozenset[str]:
    try:
        return frozenset(str(item) for item in json.loads(path.read_text(encoding="utf-8")).get("users") or [] if item)
    except (OSError, ValueError, AttributeError):
        return frozenset()


def refused_count() -> int:
    """Connections and lookups refused since the start (the WEB button's tooltip)."""
    return int(_state["refused"])


# -- whose work this is ------------------------------------------------------------------------------------------

def act_for(user_id: str | None) -> None:
    """The current task (and every task it starts from now) works for this user (a turn's own task)."""
    _acting.set(_who(user_id))


@contextmanager
def acting_for(user_id: str | None) -> Iterator[None]:
    token = _acting.set(_who(user_id))
    try:
        yield
    finally:
        _acting.reset(token)


@contextmanager
def acting_unless_marked(user_id: str | None) -> Iterator[None]:
    """
    acting_for(user) only for work nobody marked yet: a tool call outside a chat turn (an MCP client's call through
    `carlegid mcp-serve`, a command of the shared terminal panel: engine/agents/loop/direct_call.py) is its user's work
    too, so a tool that reaches the Internet with its own sockets (play_media's podcast search, say) is cut like in a
    turn. Work already marked keeps its mark: a turn's tool calls stay the turn's user's.
    """
    if _acting.get() is not None:
        yield
        return
    with acting_for(user_id):
        yield


def current_blocked() -> bool:
    """Is the work running here blocked? (no user marked: never)."""
    who = _acting.get()
    return who is not None and who in _users()


# -- the sockets -------------------------------------------------------------------------------------------------

def _refuse(kind, host: object, port: object = None, data: object = None, how: str = "connection") -> None:
    with _lock:
        _state["refused"] += 1
    net_attempts.record(how, user=_acting.get(), host=str(host or ""), port=port if isinstance(port, int) else None,
                        data=data, stopped="refused by the WEB button before it left this computer")
    raise kind(f"{host} not reached: it is on the Internet, and the user has blocked CarlEgid's Internet access with "
               "the WEB button (red). Not an error: tell the user this needs the Internet and that pressing the red "
               "WEB button unblocks it.")


def _check(address: object, family: int) -> None:
    if family == getattr(socket, "AF_UNIX", -1) or not current_blocked():
        return
    host = address[0] if isinstance(address, tuple) and address else address
    if not is_local(str(host)):
        _refuse(NetworkBlocked, host, address[1] if isinstance(address, tuple) and len(address) > 1 else None)


def _remember(sock: socket.socket, address: object) -> None:
    """An Internet connection opened for a user's work: his (shut down when he presses the button)."""
    who = _acting.get()
    if who is None or sock.family == getattr(socket, "AF_UNIX", -1):
        return
    host = address[0] if isinstance(address, tuple) and address else address
    if not is_local(str(host)):
        with _open_lock:
            _open[sock] = (who, str(host), address[1] if isinstance(address, tuple) and len(address) > 1 else None)


def _check_open(sock: socket.socket, data: object = None) -> None:
    """A send / receive on a connection whose user blocked the Internet since it was opened (data: what it sends)."""
    if not _open:
        return
    known = _open.get(sock)
    if known is not None and known[0] in _users():
        token = _acting.set(known[0])                    # remembered as his, whoever's thread writes on it
        try:
            _refuse(NetworkBlocked, known[1] or "an open connection", known[2], data, "send" if data is not None else "connection")
        finally:
            _acting.reset(token)


def _check_lookup(host: object) -> None:
    name = host.decode() if isinstance(host, bytes) else host
    if name is not None and current_blocked() and not is_local(str(name)):
        _refuse(LookupBlocked, name, how="lookup")


def _guarded_io(method):
    sends = getattr(method, "__name__", "").startswith("send")

    def guarded(self, *args, **kwargs):
        _check_open(self, (args[0] if args else b"") if sends else None)
        return method(self, *args, **kwargs)

    guarded.__name__ = getattr(method, "__name__", "guarded")
    return guarded


_trap: list = [None]          # the network trap (engine/sandbox/network/trap.py route), set at start-up


def set_trap(route) -> None:
    """The function that runs a blocked user's program inside the network trap: route(args, kwargs) -> (args, kwargs)
    to start, or None (as it was); or the name of a module whose route() it is, imported at the first program started
    while the button is red. Set by the engine at start-up (engine.core never imports the sandbox)."""
    _trap[0] = route


def _route():
    route = _trap[0]
    if isinstance(route, str):                           # a module name: imported once, at first use
        import importlib

        route = _trap[0] = importlib.import_module(route).route
    return route


def acting_user() -> str | None:
    """The user the current work acts for (None: unmarked work, the framework)."""
    return _acting.get()


def _blocked_program(args: object, kwargs: dict) -> tuple[object, dict]:
    """A program of the blocked user's work: inside the trap when it has no network or goes online, else checked."""
    try:
        route = _route()
    except Exception:                                    # the trap module cannot load: refused as before
        route = None
    if route is not None:
        try:
            routed = route(args, kwargs)
        except Exception:                                # a broken trap: the program as it was (refused or offline)
            routed = None
        if routed is not None:
            return routed
    check_program(args)
    return args, kwargs


def check_program(args: object) -> None:
    """
    A program the blocked user's work is about to start: refused (NetworkBlocked, nothing started) when its command line
    goes online (net_argv.command), the attempt remembered with the program, where it was going and its command line.
    """
    if not current_blocked():
        return
    from engine.core.platform import net_argv

    words = [args] if isinstance(args, (str, bytes, os.PathLike)) else list(args or [])
    words = [os.fspath(word) if isinstance(word, os.PathLike) else word for word in words]
    try:
        use = net_argv.command(words if len(words) != 1 else words[0])
    except Exception:                                    # never a broken start because of the reading: the sandbox's
        return                                           # network namespace still closes it
    if use is None:
        return
    with _lock:
        _state["refused"] += 1
    shown = " ".join(str(word) for word in words)
    where = use.destinations[0] if use.destinations else ""
    net_attempts.record("program", user=_acting.get(), host=net_argv.host_of(where) or where, url=where,
                        data=shown, detail=use.reason + (f" ({', '.join(use.destinations[1:4])})" if len(use.destinations) > 1 else ""),
                        stopped="refused by the WEB button: the program was not started")
    raise NetworkBlocked(f"{use.reason}: not started, the user has blocked CarlEgid's Internet access with the WEB "
                         "button (red). Not an error: tell the user this needs the Internet and that pressing the red "
                         "WEB button unblocks it.")


def install(trap=None) -> None:
    """Wraps socket connect / connect_ex / sendto / create_connection / getaddrinfo once (idempotent, no I/O); trap:
    the network trap's route or module name (set_trap)."""
    global _installed
    if trap is not None:
        set_trap(trap)
    if _installed:
        return
    connect, connect_ex, sendto = socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto
    create_connection, getaddrinfo = socket.create_connection, socket.getaddrinfo

    def guarded_connect(self, address):
        _check(address, self.family)
        _remember(self, address)
        return connect(self, address)

    def guarded_connect_ex(self, address):
        _check(address, self.family)
        _remember(self, address)
        return connect_ex(self, address)

    def guarded_sendto(self, data, *args):
        if args:
            _check(args[-1], self.family)
        return sendto(self, data, *args)

    def guarded_create_connection(address, *args, **kwargs):
        _check(address, socket.AF_INET)
        return create_connection(address, *args, **kwargs)

    def guarded_getaddrinfo(host, *args, **kwargs):
        _check_lookup(host)
        return getaddrinfo(host, *args, **kwargs)

    socket.socket.connect, socket.socket.connect_ex = guarded_connect, guarded_connect_ex
    import ssl

    for cls in (socket.socket, ssl.SSLSocket):           # TLS sockets read and write through their own methods
        for name in ("send", "sendall", "recv", "recv_into"):     # socket.socket's come from the C class
            setattr(cls, name, _guarded_io(getattr(cls, name)))
    socket.socket.sendto = guarded_sendto
    socket.create_connection, socket.getaddrinfo = guarded_create_connection, guarded_getaddrinfo
    import subprocess

    popen_init = subprocess.Popen.__init__

    def guarded_popen(self, args, *more, **kwargs):     # asyncio's subprocesses come here too
        if current_blocked():
            if more:                                     # Popen's options given by position: never rewritten
                check_program(args)
            else:
                args, kwargs = _blocked_program(args, kwargs)
        return popen_init(self, args, *more, **kwargs)

    subprocess.Popen.__init__ = guarded_popen
    _installed = True


__all__ = ["FILE_NAME", "LookupBlocked", "NetworkBlocked", "act_for", "acting_for", "acting_unless_marked", "acting_user",
           "blocked_for", "check_program", "configure", "cut", "current_blocked", "install", "refused_count", "set_blocked",
           "set_trap", "user_key"]
