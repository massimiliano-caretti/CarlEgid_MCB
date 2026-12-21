"""
GNOME Wayland capture for the desktop agent (DESK-06's portal backend): xdg-desktop-portal's ScreenCast interface
and PipeWire. NOT VERIFIED LIVE: the owner's GNOME session is checked in DESK-L1; here only fakes and a GStreamer
test pattern run (tests never open a portal, never capture a real screen).

  PortalSession   CreateSession -> SelectSources (a monitor or a window, the cursor drawn in, nothing persisted) ->
                  Start, which shows GNOME's OWN dialog: the owner picks what to share, or declines (no frame at all).
                  One dialog per stream, and a stream lives as long as its desktop session (consent once per session);
                  OpenPipeWireRemote gives the PipeWire connection, Close ends it (the session's end)
  PortalBackend   capture_stream.Backend over it: frames from portal_frames.py (this computer's Python with
                  GStreamer), the newest only, sent on damage only (unchanged = no new PipeWire frame). The stream's
                  logical position (negative left of the primary monitor) and size give the box; the frame's pixel
                  size over the logical size gives the scale (HiDPI). A shared WINDOW has no position on the desktop:
                  its frames are never actionable. The stream's end (window closed, monitor unplugged, share revoked)
                  ends the capture

D-Bus through dbus_fast (in CarlEgid's environment); without it, or without GStreamer's pipewiresrc, the backend is
refused with the reason and choose_backend()'s caller falls back to the browser's screen sharing.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from engine.tools.desktop.capture_backends import BrowserBackend
from engine.tools.desktop.capture_stream import STALE_GEN, Backend, Generations, Grab, Layout, Monitor
from engine.tools.desktop.privacy import Box, CaptureRefused, CaptureScope, Located

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"
SOURCE_MONITOR, SOURCE_WINDOW = 1, 2
CURSOR_EMBEDDED = 2
PERSIST_NONE = 0                                      # no restore token: GNOME asks again for every new stream
DIALOG_TIMEOUT_S = 120.0                              # the owner's answer to GNOME's dialog
CALL_TIMEOUT_S = 10.0
READER = Path(__file__).with_name("portal_frames.py")
SYSTEM_PYTHONS = ("/usr/bin/python3", "/usr/local/bin/python3")
HEADER = struct.Struct("<4sIIII")
VERIFIED_LIVE = False                                  # DESK-L1 sets the record straight


class PortalRefused(CaptureRefused):
    """The portal is not there, refused, or the owner declined its dialog."""


@dataclass(frozen=True)
class PortalStream:
    node: int
    source_type: int                                  # SOURCE_MONITOR / SOURCE_WINDOW
    position: tuple[int, int] | None                  # logical, may be negative; None for a window
    size: tuple[int, int]                             # logical


def _value(item):
    return getattr(item, "value", item)               # a dbus_fast Variant, or a plain value (fakes)


def parse_streams(results: dict) -> list[PortalStream]:
    found = []
    for node, properties in _value(results.get("streams")) or []:
        properties = {key: _value(value) for key, value in (properties or {}).items()}
        position = tuple(properties["position"]) if "position" in properties else None
        size = tuple(properties.get("size") or (0, 0))
        found.append(PortalStream(int(node), int(properties.get("source_type") or SOURCE_MONITOR), position, size))
    return found


class PortalSession:
    """One ScreenCast session on the session bus. `bus`: a connected dbus_fast MessageBus (or a fake with the same
    call / add_message_handler / remove_message_handler / unique_name)."""

    def __init__(self, bus):
        self.bus = bus
        self.handle = ""
        self.streams: list[PortalStream] = []

    def _message(self, **fields):
        from dbus_fast import Message

        return Message(**fields)

    @staticmethod
    def _variant(signature: str, value):
        from dbus_fast import Variant

        return Variant(signature, value)

    async def _call(self, member: str, signature: str, body: list, path: str = PORTAL_PATH, interface: str = SCREENCAST):
        reply = await asyncio.wait_for(self.bus.call(self._message(
            destination=PORTAL, path=path, interface=interface, member=member, signature=signature, body=body)),
            timeout=CALL_TIMEOUT_S)
        if reply is None or getattr(reply, "error_name", None):
            raise PortalRefused(f"the ScreenCast portal refused {member}: "
                                f"{getattr(reply, 'error_name', 'no reply')} {getattr(reply, 'body', '')}"[:300])
        return reply

    async def _request(self, member: str, signature: str, body_before: list, options: dict,
                       timeout_s: float = CALL_TIMEOUT_S) -> dict:
        """A portal method answered by a Request's Response signal: subscribed BEFORE the call (no race)."""
        token = "carlegid_" + secrets.token_hex(8)
        sender = self.bus.unique_name.lstrip(":").replace(".", "_")
        path = f"{PORTAL_PATH}/request/{sender}/{token}"
        loop = asyncio.get_running_loop()
        answer: asyncio.Future = loop.create_future()

        def handler(message):
            if getattr(message, "path", "") == path and getattr(message, "member", "") == "Response" \
                    and not answer.done():
                answer.set_result(list(message.body))
            return None

        match = f"type='signal',interface='{REQUEST}',member='Response',path='{path}'"
        await asyncio.wait_for(self.bus.call(self._message(
            destination="org.freedesktop.DBus", path="/org/freedesktop/DBus", interface="org.freedesktop.DBus",
            member="AddMatch", signature="s", body=[match])), timeout=CALL_TIMEOUT_S)
        self.bus.add_message_handler(handler)
        try:
            options = {**options, "handle_token": self._variant("s", token)}
            await self._call(member, signature, body_before + [options])
            code, results = await asyncio.wait_for(answer, timeout=timeout_s)
        except asyncio.TimeoutError:
            raise PortalRefused(f"no answer from the ScreenCast portal to {member} within {timeout_s:.0f} s") from None
        finally:
            self.bus.remove_message_handler(handler)
        if int(code) == 1:
            raise PortalRefused("the owner declined GNOME's screen sharing dialog: nothing is captured")
        if int(code) != 0:
            raise PortalRefused(f"the ScreenCast portal ended {member} (code {code})")
        return {key: _value(value) for key, value in (results or {}).items()}

    async def open(self, window: bool = False) -> list[PortalStream]:
        """The dialog: GNOME asks the owner which monitor (or window) to share. Raises PortalRefused when declined."""
        created = await self._request("CreateSession", "a{sv}", [], {
            "session_handle_token": self._variant("s", "carlegid_" + secrets.token_hex(8))})
        self.handle = str(created.get("session_handle") or "")
        if not self.handle:
            raise PortalRefused("the ScreenCast portal gave no session")
        await self._request("SelectSources", "oa{sv}", [self.handle], {
            "types": self._variant("u", SOURCE_WINDOW if window else SOURCE_MONITOR),
            "multiple": self._variant("b", False),
            "cursor_mode": self._variant("u", CURSOR_EMBEDDED),
            "persist_mode": self._variant("u", PERSIST_NONE)})
        started = await self._request("Start", "osa{sv}", [self.handle, ""], {}, timeout_s=DIALOG_TIMEOUT_S)
        self.streams = parse_streams(started)
        if not self.streams:
            raise PortalRefused("the owner shared nothing")
        return self.streams

    async def pipewire_fd(self) -> int:
        reply = await self._call("OpenPipeWireRemote", "oa{sv}", [self.handle, {}])
        value = reply.body[0]
        fds = list(getattr(reply, "unix_fds", None) or [])
        return fds[value] if 0 <= value < len(fds) else int(value)   # an index, or the fd itself (dbus_fast)

    async def close(self) -> None:
        if not self.handle:
            return
        handle, self.handle = self.handle, ""
        try:
            await self._call("Close", "", [], path=handle, interface=SESSION)
        except (PortalRefused, asyncio.TimeoutError, OSError):
            pass


def gst_python() -> str:
    """This computer's Python with GStreamer's introspection and pipewiresrc ("" = none)."""
    for python in SYSTEM_PYTHONS:
        if not Path(python).exists():
            continue
        probe = ("import gi; gi.require_version('Gst', '1.0'); from gi.repository import Gst; Gst.init(None); "
                 "raise SystemExit(0 if Gst.ElementFactory.find('pipewiresrc') else 1)")
        try:
            if subprocess.run([python, "-I", "-c", probe], capture_output=True, timeout=20).returncode == 0:
                return python
        except (OSError, subprocess.TimeoutExpired):
            continue
    return ""


class FrameReader:
    """portal_frames.py as a child: newest frame on request (blocking calls: run them in a thread)."""

    def __init__(self, argv: list[str], pass_fds: tuple[int, ...] = ()):
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, pass_fds=pass_fds, start_new_session=True)

    def request(self, force: bool) -> tuple[bytes, int, int, int, bytes]:
        """(kind, width, height, stride, data)."""
        try:
            self.process.stdin.write(b"f" if force else b"g")
            self.process.stdin.flush()
            header = self.process.stdout.read(HEADER.size)
        except (OSError, ValueError):
            header = b""
        if len(header) < HEADER.size:
            return b"GONE", 0, 0, 0, b"the frame reader stopped"
        kind, width, height, stride, length = HEADER.unpack(header)
        data = self.process.stdout.read(length) if length else b""
        return kind, width, height, stride, data

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                self.process.stdin.write(b"q")
                self.process.stdin.close()
                self.process.wait(timeout=2)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait(timeout=5)


class PortalBackend(Backend):
    """The capture stream's GNOME Wayland backend (not verified live, DESK-L1)."""

    name = "portal"

    def __init__(self, scope: CaptureScope, *, session: PortalSession | None = None, reader: FrameReader | None = None,
                 bus_factory=None):
        self.scope = scope
        self.portal = session
        self.reader = reader
        self.bus_factory = bus_factory
        self.stream: PortalStream | None = None
        self.generations = Generations()
        self._pixels: tuple[int, int] | None = None
        self._bus = None
        self.actionable = True

    async def _open(self) -> None:
        if self.reader is not None and self.stream is not None:
            return
        if self.portal is None:
            try:
                from dbus_fast import BusType
                from dbus_fast.aio import MessageBus
            except ImportError as exc:
                raise PortalRefused(f"the portal capture needs dbus_fast in CarlEgid's environment: {exc}") from exc
            factory = self.bus_factory or (lambda: MessageBus(bus_type=BusType.SESSION, negotiate_unix_fd=True))
            self._bus = await factory().connect()
            self.portal = PortalSession(self._bus)
        python = await asyncio.to_thread(gst_python) if self.reader is None else "fake"
        if not python:
            raise PortalRefused("no GStreamer with pipewiresrc for this computer's Python (gstreamer1.0-pipewire)")
        streams = self.portal.streams or await self.portal.open(window=self.scope.kind == "window")
        self.stream = streams[0]
        self.actionable = self.stream.position is not None
        if self.reader is None:
            fd = await self.portal.pipewire_fd()
            try:
                self.reader = FrameReader([python, "-I", str(READER), "--fd", str(fd), "--node", str(self.stream.node)],
                                          pass_fds=(fd,))
            finally:
                os.close(fd)

    def _box(self) -> Box:
        x, y = self.stream.position or (0, 0)
        return Box(int(x), int(y), int(self.stream.size[0]), int(self.stream.size[1]))

    async def layout(self) -> Layout:
        await self._open()
        box = self._box()
        scale = round(self._pixels[0] / box.width, 4) if self._pixels and box.width else 1.0
        name = f"portal-{self.stream.node}"
        return Layout(self.generations.of((box, self._pixels)), box, (Monitor(name, box, scale),))

    def locate_window(self, scope: CaptureScope) -> Located | None:
        if self.stream is None:
            return None
        return Located(self._box(), title="the window shared in GNOME's dialog")

    async def grab(self, box: Box, force: bool, layout: Layout) -> Grab | None:
        from engine.tools.desktop import frame_encode

        kind, width, height, stride, data = await asyncio.to_thread(self.reader.request, force)
        if kind == b"SAME":
            return None
        if kind != b"FRAM":
            raise CaptureRefused(f"the shared screen ended: {data.decode('utf-8', 'replace')[:200] or kind}")
        if self._pixels != (width, height):            # the first frame, a resolution or scale change: the layout
            self._pixels = (width, height)             # changes with it, so the scope is located again first
            return Grab(None, box, 1.0, STALE_GEN)
        image = frame_encode.to_image(data, width, height, stride)
        whole = self._box()
        scale = width / whole.width if whole.width else 1.0
        if box != whole:                               # a region inside the shared surface
            left, top = round((box.x - whole.x) * scale), round((box.y - whole.y) * scale)
            image = image.crop((left, top, left + round(box.width * scale), top + round(box.height * scale)))
        return Grab(image, box, scale, layout.generation, box)

    async def close(self) -> None:
        if self.reader is not None:
            await asyncio.to_thread(self.reader.close)
            self.reader = None
        if self.portal is not None:
            await self.portal.close()
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:
                pass
            self._bus = None


def fallback_backend(why: str) -> BrowserBackend:
    """The browser's screen sharing, with the reason the portal was not used kept for the owner."""
    backend = BrowserBackend()
    backend.why_not_portal = why
    return backend


def portal_tools() -> str:
    """"" when the portal capture's tools are here (dbus_fast, gst-inspect-1.0 with pipewiresrc), else what lacks."""
    try:
        import dbus_fast  # noqa: F401
    except ImportError:
        return "dbus_fast is not installed in CarlEgid's environment"
    if not shutil.which("gst-inspect-1.0"):
        return "GStreamer is not installed (gstreamer1.0-tools, gstreamer1.0-pipewire)"
    return "" if sys.platform.startswith("linux") else "the ScreenCast portal is a Linux desktop service"
