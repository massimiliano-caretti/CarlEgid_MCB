"""
DESK-06's GNOME Wayland backend (engine/tools/desktop/screen_portal.py) on a FAKE session bus: no portal is ever
opened and no screen captured here (its live check is DESK-L1, on the owner's session, with his OK).

  - the ScreenCast flow: CreateSession -> SelectSources (one monitor or one window, cursor drawn in, nothing
    persisted) -> Start (GNOME's own dialog) -> OpenPipeWireRemote; each Response awaited on the request path
    subscribed BEFORE the call; a declined dialog gives no frame at all
  - the stream's logical position (negative left of the primary) and the frame's pixel size give box and scale;
    a shared window is never actionable; the stream's end ends the capture
  - portal_frames.py, the PipeWire reader, answers its protocol on a GStreamer test pattern (when this computer's
    Python has GStreamer): newest frame only, SAME when nothing new came
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("dbus_fast")

from engine.tools.desktop import capture_stream as cs  # noqa: E402
from engine.tools.desktop import screen_portal as sp  # noqa: E402
from engine.tools.desktop.privacy import Box, CaptureRefused, CaptureScope  # noqa: E402


class FakeBus:
    unique_name = ":1.42"

    def __init__(self, start_code=0, streams=None):
        self.calls, self.handlers = [], []
        self.start_code = start_code
        self.streams = streams if streams is not None else [(57, {"position": (-1280, 0), "size": (1280, 720),
                                                                  "source_type": 1})]

    def add_message_handler(self, handler):
        self.handlers.append(handler)

    def remove_message_handler(self, handler):
        self.handlers.remove(handler)

    async def call(self, message):
        body = [getattr(item, "value", item) if not isinstance(item, dict) else
                {key: getattr(value, "value", value) for key, value in item.items()} for item in message.body]
        self.calls.append((message.member, body))
        if message.member in ("AddMatch", "Close"):
            return SimpleNamespace(error_name=None, body=[])
        if message.member == "OpenPipeWireRemote":
            return SimpleNamespace(error_name=None, body=[0], unix_fds=[99])
        token = body[-1]["handle_token"]
        path = f"/org/freedesktop/portal/desktop/request/1_42/{token}"
        assert any(member == "AddMatch" and path in args[0] for member, args in self.calls)   # subscribed first
        results = {"CreateSession": (0, {"session_handle": "/org/freedesktop/portal/desktop/session/1_42/s"}),
                   "SelectSources": (0, {}),
                   "Start": (self.start_code, {"streams": self.streams})}[message.member]
        signal = SimpleNamespace(path=path, member="Response", body=list(results))
        asyncio.get_running_loop().call_soon(lambda: [handler(signal) for handler in list(self.handlers)])
        return SimpleNamespace(error_name=None, body=[path])


def test_the_screencast_flow_asks_once_and_persists_nothing():
    async def scenario():
        bus = FakeBus()
        session = sp.PortalSession(bus)
        streams = await session.open(window=False)
        fd = await session.pipewire_fd()
        await session.close()
        return bus, streams, fd
    bus, streams, fd = asyncio.run(scenario())
    members = [member for member, _body in bus.calls if member != "AddMatch"]
    assert members == ["CreateSession", "SelectSources", "Start", "OpenPipeWireRemote", "Close"]
    select = next(body for member, body in bus.calls if member == "SelectSources")[-1]
    assert select["types"] == sp.SOURCE_MONITOR and select["persist_mode"] == sp.PERSIST_NONE
    assert select["multiple"] is False and select["cursor_mode"] == sp.CURSOR_EMBEDDED
    assert streams == [sp.PortalStream(57, sp.SOURCE_MONITOR, (-1280, 0), (1280, 720))] and fd == 99


def test_a_declined_dialog_gives_no_frame():
    with pytest.raises(sp.PortalRefused, match="declined"):
        asyncio.run(sp.PortalSession(FakeBus(start_code=1)).open())
    with pytest.raises(sp.PortalRefused, match="shared nothing"):
        asyncio.run(sp.PortalSession(FakeBus(streams=[])).open())


class FakeReader:
    def __init__(self, answers):
        self.answers = list(answers)
        self.closed = False

    def request(self, force):
        return self.answers.pop(0)

    def close(self):
        self.closed = True


def _frame(width, height, colour=b"\x10\x20\x30\x00"):
    return b"FRAM", width, height, width * 4, colour * (width * height)


def _session_stub():
    return SimpleNamespace(alive=lambda: True, switch=SimpleNamespace(tripped=None), release_hooks=[],
                           capture_stream=None)


def test_the_portal_backend_maps_a_hidpi_monitor_left_of_the_primary(monkeypatch):
    portal = sp.PortalSession(FakeBus())
    portal.streams = [sp.PortalStream(57, sp.SOURCE_MONITOR, (-1280, 0), (1280, 720))]
    reader = FakeReader([_frame(2560, 1440), _frame(2560, 1440), (b"SAME", 0, 0, 0, b""),
                         (b"GONE", 0, 0, 0, b"the stream ended")])
    backend = sp.PortalBackend(CaptureScope("monitor", monitor=0), session=portal, reader=reader)

    async def scenario():
        stream = cs.CaptureStream(_session_stub(), CaptureScope("monitor", monitor=0), backend,
                                  secrets=lambda box: [Box(-1270, 10, 10, 10)])
        first = await stream.capture_once()            # the first frame gives the pixel size: located again
        frame = await stream.capture_once()
        same = await stream.capture_once()
        with pytest.raises(CaptureRefused, match="ended"):
            await stream.capture_once()
        await backend.close()
        return first, frame, same, stream
    first, frame, same, stream = asyncio.run(scenario())
    assert first is None and same is None
    assert frame.box == Box(-1280, 0, 1280, 720) and frame.scale == 2.0 and frame.image.size == (2560, 1440)
    assert frame.image.getpixel((25, 25)) == (0, 0, 0) and frame.image.getpixel((0, 0)) == (0x30, 0x20, 0x10)
    assert stream.to_screen(frame, 200, 100) == (-1180, 50) and reader.closed


def test_a_shared_window_is_never_actionable():
    portal = sp.PortalSession(FakeBus())
    portal.streams = [sp.PortalStream(60, sp.SOURCE_WINDOW, None, (800, 600))]
    backend = sp.PortalBackend(CaptureScope("window", window=0), session=portal,
                               reader=FakeReader([_frame(800, 600), _frame(800, 600)]))

    async def scenario():
        stream = cs.CaptureStream(_session_stub(), CaptureScope("window", window=0), backend, secrets=lambda box: [])
        await stream.capture_once()
        return stream, await stream.capture_once()
    stream, frame = asyncio.run(scenario())
    assert frame.box == Box(0, 0, 800, 600) and not frame.actionable
    with pytest.raises(cs.StaleFrame):
        stream.to_screen(frame, 1, 1)


def _gst_python() -> str:
    probe = "import gi; gi.require_version('Gst', '1.0'); from gi.repository import Gst"
    for python in sp.SYSTEM_PYTHONS:
        try:
            if subprocess.run([python, "-I", "-c", probe], capture_output=True, timeout=20).returncode == 0:
                return python
        except (OSError, subprocess.TimeoutExpired):
            continue
    return ""


def test_the_frame_reader_protocol_on_a_test_pattern():
    python = _gst_python()
    if not python:
        pytest.skip("no GStreamer introspection for this computer's Python")
    reader = sp.FrameReader([python, "-I", str(sp.READER), "--test", "64x48"])
    try:
        kind, width, height, stride, data = reader.request(force=True)
        assert (kind, width, height, stride, len(data)) == (b"FRAM", 64, 48, 256, 64 * 48 * 4)
        answers = {reader.request(force=False)[0] for _ in range(3)}
        assert answers <= {b"FRAM", b"SAME"}
    finally:
        reader.close()
    assert reader.process.returncode == 0


def test_without_the_tools_the_reason_is_said(monkeypatch):
    monkeypatch.setattr(sp.shutil, "which", lambda name: None)
    assert "GStreamer" in sp.portal_tools() or sys.platform != "linux"
    assert sp.VERIFIED_LIVE is False
