"""
The overlay drawn by CarlEgid's own GNOME Shell extension (DESK-D1, owner 2026-12-22: option a). GNOME on Wayland has
no click-through layer for other programs, so the shell itself draws the ink and the bar above every window:
integrations/gnome-shell/carlegid-overlay@carlegid (installed by scripts/install/install_gnome_overlay.py --user).
Imported by overlay_window.ensure() only (desktop_agent.overlay on), never at start-up.

  where()     why the extension is not used here ("" = it may be): overlay_window "interface" or "xwayland"; "auto"
              on an X11 session (the X11 window is proven there); not GNOME; no XDG_RUNTIME_DIR; its socket absent
              (not installed, not enabled, or GNOME not yet restarted after the install)
  unsafe()    the socket's checks BEFORE connecting: its folder a real folder of this user with no access for others
              (0700), the socket a real socket (never a link) of this user with no access for others (0600)
  peer()      the checks AFTER connecting, from the kernel (SO_PEERCRED): the listening process runs as this user
              and is gnome-shell itself; anything else is refused and nothing is sent to it
  Link        the connection, with overlay_window.Window's commands (draw, hide, show, shows, alive, close) and the
              same protocol (one JSON object per line; protocol.js on the other side checks every line): the
              acknowledgements, the bar's buttons (clear, stop) reported to overlay.window_event; xids is empty (the
              shell's actors are no X window, never a target)
  start()     (Link, "") or (None, why): the backend choice of overlay_window.ensure(), which keeps the interface's ink
              (and the X11 window where it runs) when the extension is not there: never worse than before
"""

from __future__ import annotations

import json
import os
import socket
import stat
import struct
import threading
import time
from collections import deque
from pathlib import Path

UUID = "carlegid-overlay@carlegid"
SOCKET_DIR, SOCKET_NAME = "carlegid-overlay", "overlay.sock"
PROTO = 1
SHELL_PROCESS = "gnome-shell"
CONNECT_S = 1.0
MAX_LINE = 262144
INSTALL = "python scripts/install/install_gnome_overlay.py, then log out and in"


def socket_path(env) -> Path | None:
    runtime = str(env.get("XDG_RUNTIME_DIR") or "")
    return Path(runtime) / SOCKET_DIR / SOCKET_NAME if runtime else None


def gnome(env) -> bool:
    return "GNOME" in str(env.get("XDG_CURRENT_DESKTOP") or "").upper().split(":")


def wayland(env) -> bool:
    return bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE") == "wayland"


def where(section, env) -> str:
    mode = str(getattr(section, "overlay_window", "auto") or "auto")
    if mode in ("interface", "xwayland"):
        return f"desktop_agent.overlay_window is {mode}: the GNOME Shell extension is not used"
    if mode != "gnome" and not wayland(env):
        return "not a Wayland session: the X11 window draws the ink"
    if not gnome(env):
        return "not a GNOME desktop: the CarlEgid GNOME Shell extension cannot run here"
    path = socket_path(env)
    if path is None:
        return "no XDG_RUNTIME_DIR: the CarlEgid GNOME Shell extension cannot be reached"
    if not os.path.lexists(path):
        return f"the CarlEgid GNOME Shell extension is not running (to install it: {INSTALL})"
    return ""


def unsafe(path: Path, uid: int) -> str:
    """Why the socket may not be trusted ("" = it may): checked on the path itself, never following a link."""
    try:
        folder, sock = os.lstat(path.parent), os.lstat(path)
    except OSError as exc:
        return f"the extension's socket cannot be read: {exc.strerror}"
    if not stat.S_ISDIR(folder.st_mode) or folder.st_uid != uid or folder.st_mode & 0o077:
        return f"refused: {path.parent} is not a private folder of this user (0700)"
    if not stat.S_ISSOCK(sock.st_mode) or sock.st_uid != uid or sock.st_mode & 0o077:
        return f"refused: {path} is not a private socket of this user (0600)"
    return ""


def _credentials(conn: socket.socket) -> tuple[int, int, int]:
    raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", raw)                    # pid, uid, gid


def peer(conn: socket.socket, uid: int, process: str = SHELL_PROCESS, proc: Path = Path("/proc")) -> str:
    """Why the process listening may not be trusted ("" = it may): this user's gnome-shell only."""
    try:
        pid, peer_uid, _gid = _credentials(conn)
    except OSError as exc:
        return f"refused: the extension's peer credentials cannot be read ({exc.strerror})"
    if peer_uid != uid:
        return "refused: the overlay socket belongs to another user's process"
    try:
        name = (proc / str(pid) / "comm").read_text(encoding="utf-8").strip()
    except OSError:
        name = ""
    if name != process:
        return f"refused: the overlay socket is held by {name or 'an unknown process'}, not {process}"
    return ""


class Link:
    kind = "gnome"

    def __init__(self, conn: socket.socket, on_event):
        self.conn, self.on_event = conn, on_event
        self.ready = False
        self.info: dict = {}
        self.xids: frozenset[int] = frozenset()        # the shell's actors: no X window, never a target
        self._reader = conn.makefile("rb")
        self._lock = threading.Lock()
        self._seq = 0
        self._acks: dict[int, threading.Event] = {}
        self._sent: dict[int, float] = {}
        self._hello = threading.Event()
        self._showing = False
        self._hidden = False
        self.draw_ms: deque[float] = deque(maxlen=200)
        self.hide_ms: deque[float] = deque(maxlen=200)
        self._thread = threading.Thread(target=self._read, name="carlegid-overlay-gnome", daemon=True)
        self._thread.start()

    @classmethod
    def connect(cls, path: Path, on_event, uid: int | None = None, process: str = SHELL_PROCESS,
                timeout: float = CONNECT_S) -> tuple["Link | None", str]:
        uid = os.getuid() if uid is None else uid
        why = unsafe(path, uid)
        if why:
            return None, why
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            conn.settimeout(timeout)
            conn.connect(str(path))
            conn.settimeout(None)
        except OSError as exc:
            conn.close()
            return None, f"the CarlEgid GNOME Shell extension did not answer: {exc.strerror or exc}"
        why = peer(conn, uid, process)
        if why:
            conn.close()
            return None, why
        link = cls(conn, on_event)
        link._send({"op": "hello", "proto": PROTO}, hello=True)
        link._hello.wait(timeout)
        if not link.ready:
            link.close()
            why = str(link.info.get("error") or "") or "the CarlEgid GNOME Shell extension did not answer the hello"
            return None, why
        return link, ""

    # ---- the extension's answers
    def _read(self) -> None:
        try:
            while True:
                line = self._reader.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    break
                try:
                    message = json.loads(line)
                except ValueError:
                    break                               # the extension never sends a bad line: end it
                if not isinstance(message, dict):
                    break
                self._answer(message)
        except (OSError, ValueError):
            pass
        self.ready = False
        self._hello.set()
        with self._lock:
            waiting, self._acks = list(self._acks.values()), {}
        for event in waiting:
            event.set()

    def _answer(self, message: dict) -> None:
        if "ready" in message:
            self.info = message
            if message.get("proto") == PROTO and message.get("uuid") == UUID:
                self.ready = bool(message.get("ready"))
            else:
                self.info = {"error": f"the GNOME Shell extension speaks another protocol ({message.get('proto')}): "
                                      f"install it again ({INSTALL})"}
            self._hello.set()
        elif "ack" in message:
            seq = int(message.get("ack") or 0)
            with self._lock:
                sent = self._sent.pop(seq, None)
                event = self._acks.pop(seq, None)
            if sent is not None:
                elapsed = round((time.perf_counter() - sent) * 1000, 3)
                (self.hide_ms if message.get("op") == "hide" else self.draw_ms).append(elapsed)
            if event is not None:
                event.set()
        elif message.get("event") in ("clear", "stop"):
            try:
                self.on_event(str(message["event"]))
            except Exception:                           # a gesture never breaks the reader
                pass

    def _send(self, command: dict, wait: float = 0.0, hello: bool = False) -> bool:
        event = threading.Event() if wait else None
        with self._lock:
            if not (self.ready or hello):
                return False
            self._seq += 1
            command["seq"] = self._seq
            self._sent[self._seq] = time.perf_counter()
            if event is not None:
                self._acks[self._seq] = event
            try:
                self.conn.sendall((json.dumps(command, separators=(",", ":"), ensure_ascii=False) + "\n").encode())
            except OSError:
                self.ready = False
                return False
        return event.wait(wait) if event is not None else True

    # ---- commands (overlay_window.Window's)
    def draw(self, items: list[dict], bar: dict) -> bool:
        self._showing = bool(items) or bool(bar.get("show") and bar.get("lines"))
        return self._send({"op": "draw", "items": [_item(item) for item in items], "bar": _bar(bar)})

    def hide(self, timeout: float) -> bool:
        self._hidden = True
        return self._send({"op": "hide"}, wait=timeout)

    def show(self) -> bool:
        self._hidden = False
        return self._send({"op": "show"})

    def shows(self) -> bool:
        return self._showing and not self._hidden

    def alive(self) -> bool:
        return self.ready and self._thread.is_alive()

    def close(self) -> None:
        self._send({"op": "quit"})
        self.ready = False
        try:
            self.conn.shutdown(socket.SHUT_RDWR)        # the reader's readline returns: its lock is let go
        except OSError:
            pass
        if self._thread is not threading.current_thread():
            self._thread.join(1.0)
        for closing in (self._reader.close, self.conn.close):
            try:
                closing()
            except OSError:
                pass


ITEM_FIELDS = ("kind", "x", "y", "x2", "y2", "w", "h", "r", "label", "text")


def _item(item: dict) -> dict:
    """Only what the extension draws (no id, no 'auto'); the label and the note already in the owner's language."""
    return {name: item[name] for name in ITEM_FIELDS if name in item and isinstance(item[name], (int, float, str))}


def _bar(bar: dict) -> dict:
    labels = bar.get("labels") or {}
    return {"show": bool(bar.get("show")), "lines": [str(line) for line in bar.get("lines") or []],
            "labels": {name: str(labels.get(name) or "") for name in ("clear", "stop")}}


def start(env, on_event) -> tuple[Link | None, str]:
    path = socket_path(env)
    if path is None:
        return None, "no XDG_RUNTIME_DIR: the CarlEgid GNOME Shell extension cannot be reached"
    return Link.connect(path, on_event, process=SHELL_PROCESS)
