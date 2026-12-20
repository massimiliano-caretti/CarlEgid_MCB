"""
The priority stop (engine/tools/desktop/stop.py, DESK-03) and the typing fixes of TODAY's desktop tools
(engine/tools/desktop/backends.py), offline with fakes: no display is touched here (the live checks in a private Xvfb
are tests/unit/tools/desktop/test_desktop_stop_live.py).

  - a newline is sent as the Return key and an upper-case letter that is not on the keyboard (À È Ì) as shift + its
    Unicode key; a text with neither is still ONE `xdotool type` (the argv of before)
  - a killed input program (a stopped turn, its time limit) is followed by the release of every held key and button
  - the stop switch cancels the input in flight, acknowledges once it has ENDED, then releases; nothing passes after
    it (every input refused) until the owner re-arms it; a second stop changes nothing
  - the watchdog, the stop words, the double Escape gesture
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from types import SimpleNamespace

import pytest

from engine.tools.desktop import backends, control
from engine.tools.desktop import stop as desktop_stop


@pytest.fixture(autouse=True)
def x11_session(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":95")                       # a name only: nothing here connects to it
    yield
    desktop_stop._SWITCHES.clear()


def fake_xdotool(monkeypatch) -> list:
    calls = []

    async def fake(*args, timeout_s=control.XDOTOOL_TIMEOUT_S):
        calls.append(args)
        return 0, ""
    monkeypatch.setattr(control, "run_xdotool", fake)
    return calls


# --------------------------------------------------------------------------- #
# Typing: newlines and upper-case accented letters (DESK-00 E3, E4, E8)
# --------------------------------------------------------------------------- #

def test_a_newline_is_the_return_key_and_accented_capitals_keep_their_case():
    assert backends.xdotool_segments("Riga uno\nRiga due") == [("type", "Riga uno"), ("key", "Return"),
                                                               ("type", "Riga due")]
    assert backends.xdotool_segments("a\r\nb\rc") == [("type", "a"), ("key", "Return"), ("type", "b"),
                                                      ("key", "Return"), ("type", "c")]
    assert backends.xdotool_segments("àèé ÀÈÌ ß") == [("type", "àèé "), ("key", "shift+U00C0"),
                                                       ("key", "shift+U00C8"), ("key", "shift+U00CC"),
                                                       ("type", " ß")]
    assert backends.xdotool_segments("Perché è già così, ABC €5") == [("type", "Perché è già così, ABC €5")]
    assert backends.xdotool_segments("\n") == [("key", "Return")]
    assert backends.xdotool_segments("ΩЖ") == [("key", "shift+U03A9"), ("key", "shift+U0416")]


def test_typing_sends_the_parts_in_order_and_a_plain_text_as_before(monkeypatch):
    calls = fake_xdotool(monkeypatch)
    assert asyncio.run(backends.type_text("plain text", 15.0)) == (0, "")
    assert calls == [("type", "--delay", "20", "--", "plain text")]          # unchanged: one program
    calls.clear()
    assert asyncio.run(backends.type_text("First\nÈ", 15.0)) == (0, "")
    assert calls == [("type", "--delay", "20", "--", "First"), ("key", "--", "Return"),
                     ("key", "--", "shift+U00C8")]


def test_a_failing_part_stops_the_rest(monkeypatch):
    calls = []

    async def fake(*args, timeout_s=control.XDOTOOL_TIMEOUT_S):
        calls.append(args)
        return (1, "boom") if args[0] == "key" else (0, "")
    monkeypatch.setattr(control, "run_xdotool", fake)
    assert asyncio.run(backends.type_text("a\nb", 15.0)) == (1, "boom")
    assert calls == [("type", "--delay", "20", "--", "a"), ("key", "--", "Return")]


# --------------------------------------------------------------------------- #
# A killed input program: everything released (today's tools)
# --------------------------------------------------------------------------- #

class _SleepingProcess:
    """Stands for xdotool: runs until killed."""

    def __init__(self):
        self.pid = os.getpid() + 10_000_000            # never a real process group (os.killpg is faked)
        self.returncode = None
        self._done = asyncio.Event()

    async def communicate(self):
        await self._done.wait()
        return b"", b""

    async def wait(self):
        await self._done.wait()
        return self.returncode

    def die(self):
        self.returncode = -9
        self._done.set()


def _fake_spawn(monkeypatch) -> list:
    processes = []

    async def start(*_argv, **_kwargs):
        process = _SleepingProcess()
        processes.append(process)
        return process
    monkeypatch.setattr(control.spawn, "start", start)
    monkeypatch.setattr(control.os, "killpg", lambda _pid, _sig: processes[-1].die())
    return processes


def test_a_stopped_turn_kills_the_input_program_then_releases_everything(monkeypatch):
    _fake_spawn(monkeypatch)
    order = []
    monkeypatch.setattr(desktop_stop, "release_inputs_now", lambda backend=None: order.append("released") or (2, 1, ""))

    async def scenario():
        call = asyncio.ensure_future(control.run_xdotool("type", "--delay", "20", "--", "x" * 2000))
        await asyncio.sleep(0.05)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
    asyncio.run(scenario())
    record = desktop_stop.last_stop()
    assert order == ["released"] and record.source == "turn_stopped"
    assert record.keys_released == 2 and record.buttons_released == 1
    assert record.requested_ns <= record.ack_ns <= record.released_ns


def test_a_timed_out_input_program_releases_too_and_a_query_does_not(monkeypatch):
    _fake_spawn(monkeypatch)
    released = []
    monkeypatch.setattr(desktop_stop, "release_inputs_now", lambda backend=None: released.append(1) or (0, 0, ""))
    assert asyncio.run(control.run_xdotool("key", "--", "a", timeout_s=0.05))[0] == 124
    assert released == [1]
    assert asyncio.run(control.run_xdotool("getactivewindow", timeout_s=0.05))[0] == 124
    assert released == [1]                                     # nothing was pressed: nothing to release


# --------------------------------------------------------------------------- #
# The stop switch
# --------------------------------------------------------------------------- #

def test_the_switch_cancels_the_input_then_releases_and_refuses_everything_after(monkeypatch):
    events = []
    switch = desktop_stop.switch_for(desktop_stop.current_desktop())
    switch.release_with(lambda: events.append("release") or (1, 0, ""))
    calls = fake_xdotool(monkeypatch)

    async def typing():
        try:
            await asyncio.sleep(10)
        finally:
            events.append("input ended")

    async def scenario():
        switch.enqueue("next step")
        task = switch.track(asyncio.ensure_future(typing()))
        await asyncio.sleep(0.01)
        record = await switch.stop("button")
        assert task.cancelled()
        return record
    record = asyncio.run(scenario())
    assert events == ["input ended", "release"]                 # released only once the input had ended
    assert record.source == "button" and record.ack_ms() is not None and record.real_stop_ms() >= record.ack_ms()
    assert record.keys_released == 1
    with pytest.raises(desktop_stop.Stopped):
        switch.take()                                           # the queue was emptied and stays closed
    assert asyncio.run(backends.click(1, 2, "1", False, 5.0))[0] == 1
    assert asyncio.run(backends.type_text("x", 5.0))[1].startswith("refused: the desktop was stopped")
    assert asyncio.run(backends.press_keys("Return", 5.0))[0] == 1 and calls == []
    assert switch.trip("watchdog") is record                    # a second stop changes nothing
    switch.rearm()                                              # the owner's explicit resume
    assert asyncio.run(backends.press_keys("Return", 5.0)) == (0, "") and calls == [("key", "--", "Return")]


def test_a_stop_with_nothing_in_flight_releases_at_once():
    released = []
    switch = desktop_stop.StopSwitch("x11:94", release=lambda: released.append(1) or (0, 0, ""))
    record = switch.trip("double_escape")
    assert released == [1] and record.released_ns is not None and record.source == "double_escape"
    assert desktop_stop.StopSwitch("x", release=lambda: (0, 0, "")).trip("not-a-source").source == "button"


def test_a_stop_from_another_thread_reaches_the_loops_task():
    import threading

    released = []
    switch = desktop_stop.StopSwitch("x11:93", release=lambda: released.append(1) or (0, 0, ""))

    async def scenario():
        task = switch.track(asyncio.ensure_future(asyncio.sleep(10)))
        threading.Thread(target=switch.trip, args=("voice",)).start()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.to_thread(switch._finished.wait, 2)
    asyncio.run(scenario())
    assert released == [1]


def test_the_watchdog_stops_when_the_heartbeat_is_lost():
    now = [0.0]
    switch = desktop_stop.StopSwitch("x11:92", release=lambda: (0, 0, ""))
    watchdog = desktop_stop.Watchdog(switch, timeout_s=5.0, clock=lambda: now[0])
    now[0] = 4.0
    assert not watchdog.check() and switch.tripped is None
    watchdog.beat()
    now[0] = 8.9
    assert not watchdog.check()
    now[0] = 9.2
    assert watchdog.check() and switch.tripped.source == "watchdog"


@pytest.mark.parametrize("said, stop", [("stop", True), ("Fermati!", True), ("fermati subito", True),
                                        ("basta così", True), ("ferma", True), ("stoppa tutto", True),
                                        ("non fermarti mai più qui adesso", False), ("apri il documento", False),
                                        ("", False), ("the bus stop near the station", False)])
def test_the_stop_words(said, stop):
    assert desktop_stop.is_stop_word(said) is stop


def test_double_escape_within_a_second():
    from engine.tools.desktop.x11 import DoubleEscape

    gesture = DoubleEscape(1.0)
    assert not gesture.press(10.0) and gesture.press(10.8)          # twice within a second
    assert not gesture.press(20.0) and not gesture.press(21.5)      # too slow: the second starts a new pair
    assert gesture.press(22.0)


def test_release_without_any_backend_reports_and_never_raises(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    keys, buttons, error = desktop_stop.release_inputs_now(backends.XDOTOOL)
    assert (keys, buttons) == (0, 0) and "DISPLAY" in error
    assert desktop_stop.release_inputs_now("nothing")[2] == "no input backend"


def test_with_the_gate_off_the_tools_import_nothing_new(monkeypatch):
    calls = fake_xdotool(monkeypatch)
    import engine.tools.desktop as package

    for name in ("gated", "confirm"):
        monkeypatch.delitem(sys.modules, f"engine.tools.desktop.{name}", raising=False)
        monkeypatch.delattr(package, name, raising=False)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
        desktop_agent=SimpleNamespace(gate_existing_tools=False))))
    asyncio.run(control.MouseClickTool().run({"x": 5, "y": 6}, context))
    asyncio.run(control.KeyboardKeyTool().run({"keys": "Return"}, context))
    assert calls == [("mousemove", "5", "6", "click", "--repeat", "1", "1"), ("key", "--", "Return")]
    assert "engine.tools.desktop.gated" not in sys.modules and "engine.tools.desktop.confirm" not in sys.modules
    assert not hasattr(package, "gated") and not hasattr(package, "confirm")


def test_the_stop_is_acknowledged_only_after_the_release_and_its_x_fence(monkeypatch):
    """A key the X server was still reading from the killed program used to land after "stopped": the ack now comes
    after the release (which synchronises with the server) and carries the server's time at that fence."""
    _fake_spawn(monkeypatch)
    order = []

    def release(backend=None):
        order.append(("released", time.monotonic_ns()))
        desktop_stop._FENCE_MS[:] = [123456]
        return 0, 0, ""
    monkeypatch.setattr(desktop_stop, "release_inputs_now", release)

    async def scenario():
        call = asyncio.ensure_future(control.run_xdotool("type", "--delay", "20", "--", "x" * 2000))
        await asyncio.sleep(0.05)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
    asyncio.run(scenario())
    record = desktop_stop.last_stop()
    assert record.ack_ns >= order[0][1] and record.x_fence_ms == 123456 and desktop_stop._FENCE_MS == []
    switch = desktop_stop.StopSwitch("x11:92", release=lambda: release())
    tripped = switch.trip("button")
    assert tripped.ack_ns >= order[1][1] and tripped.ack_ns == tripped.released_ns and tripped.x_fence_ms == 123456
