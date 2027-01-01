"""
The engine side of carlegid-deskd, the desktop helper (engine/tools/desktop/deskd_proto.py, deskd_client.py,
deskd_route.py, deskd_build.py and backends.py's hook; docs/DESKD.md), against a stand-in helper
(tests/support/fake_deskd.py) that speaks the protocol with no X server: nothing is typed or clicked anywhere.

The wire format and the held page round-trip; a helper that echoes the wrong token or answers from another pid is
refused; a hung helper is killed and the engine releases by itself (at the stop, and by the watchdog without one);
a dead helper is noticed at once; actions carry the epoch decided when they were sent and an older one is refused;
the route keeps today's path while there is no session or no binary, sends the tools' input to the helper during a
session, sends STOP when the turn is cancelled and ends the helper with the session; the doctor's row exists only
while desktop_agent is on.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import struct
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import backends, deskd_client, deskd_proto as proto, deskd_route, deskd_release
from engine.tools.desktop import session as desk

ROOT = Path(__file__).resolve().parents[4]
FAKE = ROOT / "tests" / "support" / "fake_deskd.py"
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the helper's descriptors and memfds are Linux's")


def fake_binary(folder: Path, mode: str = "ok") -> tuple[Path, Path]:
    """An executable that runs the stand-in in `mode`; (binary, the file its received actions are logged to)."""
    log = folder / f"actions_{mode}.jsonl"
    binary = folder / f"carlegid-deskd-{mode}"
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" --mode {mode} --log "{log}" "$@"\n',
                      encoding="utf-8")
    binary.chmod(0o755)
    return binary, log


def actions(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


class Releases:
    """Stands for the engine's own X connection (deskd_release.XlibFallback): records, touches nothing."""

    def __init__(self):
        self.pages = []

    def release(self, page):
        self.pages.append(page)
        return 0

    def release_and_repeat(self, read_page):
        return self.release(read_page())

    def close(self):
        pass


def start(folder: Path, mode: str = "ok"):
    binary, log = fake_binary(folder, mode)
    client = deskd_client.DeskdClient.start(binary, display=":97", fallback=False)
    client._fallback = Releases()
    return client, log


def wait_for(predicate, timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture(autouse=True)
def no_display_is_touched(monkeypatch):
    """The engine's emergency connection is never opened here (the route starts clients with it)."""
    monkeypatch.setattr(deskd_release.XlibFallback, "open", lambda self: False)
    yield
    desk.stop_all("test end")
    desk._LEASES.clear()


# --------------------------------------------------------------------------- #
# The wire format and the held page
# --------------------------------------------------------------------------- #

def test_messages_round_trip_and_foreign_ones_are_ignored():
    data = proto.encode(proto.CLICK, 7, 3, b"body")
    header, body = proto.decode(data)
    assert (header.kind, header.seq, header.epoch, body) == (proto.CLICK, 7, 3, b"body")
    assert len(proto.encode(proto.PING, 1, 1)) == proto.HEADER.size == 16
    assert proto.decode(b"short") is None
    assert proto.decode(b"XX" + data[2:]) is None                          # another magic
    assert proto.decode(data[:2] + bytes([proto.PROTO_MAJOR + 1]) + data[3:]) is None   # another major version


def test_the_held_page_lists_the_most_recent_press_first():
    page = bytearray(proto.PAGE)
    proto.prepare_page(page, b"t" * 32, (1920, 1080, 3))
    assert page[:4] == proto.PAGE_MAGIC and bytes(page[proto.OFF_TOKEN:proto.OFF_TOKEN + 32]) == b"t" * 32
    struct.pack_into("<Q", page, proto.OFF_HELD, proto.KIND_KEY | 50 << 8 | 1 << 32)          # Shift, first
    struct.pack_into("<Q", page, proto.OFF_HELD + 8 * 9, proto.KIND_BUTTON | 1 << 8 | 2 << 32)  # button 1, later
    struct.pack_into("<II", page, proto.OFF_SCRATCH, 250, 0xC8)
    page[proto.OFF_TOUCHED_KEYS + 50 // 8] |= 1 << (50 % 8)
    struct.pack_into("<I", page, proto.OFF_TOUCHED_BUTTONS, 1 << 1)
    view = proto.read_page(page)
    assert view.held == [(proto.KIND_BUTTON, 1), (proto.KIND_KEY, 50)]
    assert view.scratch == [(250, 0xC8)] and view.touched_keys == [50] and view.touched_buttons == [1]


def test_text_is_cut_into_parts_without_splitting_a_character():
    text = "àÈ€" * 30000
    parts = deskd_client._chunks(text, proto.ACT_MAX - 64)
    assert len(parts) > 1 and all(len(part) <= proto.ACT_MAX - 64 for part in parts)
    assert b"".join(parts).decode("utf-8") == text
    assert deskd_client._chunks("", 100) == [b""]


# --------------------------------------------------------------------------- #
# The client against the stand-in
# --------------------------------------------------------------------------- #

def test_the_helper_answers_and_actions_carry_the_epoch_decided_when_sent(tmp_path):
    client, log = start(tmp_path)
    try:
        assert client.hello.pid == client.process.pid and client.hello.has("xtest") and client.cold_start_ms > 0

        async def scenario():
            first = await client.click(10, 20)
            typed = await client.type_text("Perché È")
            decided = client.epoch
            ack = client.stop()                                        # a stop after the decision
            late = await client.keys("ctrl+s", epoch=decided)
            fresh = await client.keys("ctrl+s")
            return first, typed, ack, late, fresh
        first, typed, ack, late, fresh = asyncio.run(scenario())
        assert first.ok and typed.ok and fresh.ok
        assert ack.epoch == client.epoch > 1 and not ack.fallback and ack.acked_ns >= ack.requested_ns
        assert late.status == proto.STALE_EPOCH                        # never sent to X by the real helper
        kinds = [entry["kind"] for entry in actions(log)]
        assert kinds == ["click", "type", "keys", "keys"]
        typed_body = bytes.fromhex(actions(log)[1]["body"])
        assert typed_body[proto.TYPE_BODY.size:].decode("utf-8") == "Perché È"
    finally:
        client.close()
    assert client.process.poll() is not None


@pytest.mark.parametrize("mode, refusal", [("bad_token", "token"), ("bad_pid", "another process"),
                                           ("exit_early", "exited before HELLO")])
def test_a_helper_that_is_not_the_one_spawned_is_refused(tmp_path, mode, refusal):
    binary, _log = fake_binary(tmp_path, mode)
    with pytest.raises(deskd_client.DeskdError, match=refusal):
        deskd_client.DeskdClient.start(binary, display=":97", fallback=False)


def test_no_display_no_helper(tmp_path, monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    binary, _log = fake_binary(tmp_path)
    with pytest.raises(deskd_client.DeskdError, match="X display"):
        deskd_client.DeskdClient.start(binary, display="", fallback=False)


def test_a_hung_helper_is_killed_and_the_engine_releases_at_the_stop(tmp_path):
    client, _log = start(tmp_path, "mute")
    try:
        started = time.monotonic()
        ack = client.stop()
        assert ack.fallback and ack.partial and time.monotonic() - started < 1.0
        assert wait_for(lambda: client.process.poll() is not None)      # SIGKILLed: it can send nothing more
        assert client.dead and client._fallback.pages and client.events.fallback_releases
    finally:
        client.close()


def test_the_watchdog_catches_a_hang_without_any_stop(tmp_path):
    client, _log = start(tmp_path, "mute")
    try:
        assert wait_for(lambda: bool(client.dead), 2.0), "no PONG: the watchdog must declare the helper hung"
        assert "PING" in client.dead
        assert wait_for(lambda: bool(client._fallback.pages))           # a moment after `dead`, on the watchdog's thread
        assert wait_for(lambda: client.process.poll() is not None)
    finally:
        client.close()


def test_a_dead_helper_is_noticed_at_once_and_its_inputs_released(tmp_path):
    client, _log = start(tmp_path)
    try:
        os.kill(client.process.pid, signal.SIGKILL)
        assert wait_for(lambda: bool(client.events.fallback_releases), 2.0)
        assert "exited" in client.dead and client._fallback.pages
        with pytest.raises(deskd_client.DeskdError, match="gone"):
            asyncio.run(client.click(1, 1))
    finally:
        client.close()


def test_the_helpers_trace_is_off_unless_an_absolute_file_is_named(tmp_path, monkeypatch):
    """CARLEGID_DESKD_TRACE: the helper gets the switch and its stderr goes to that file, appended; unset or relative
    (or unwritable), the helper sees no switch and its stderr stays closed."""
    binary, _log = fake_binary(tmp_path)
    shown = tmp_path / "carlegid-deskd-shows-env"
    shown.write_text(f'#!/bin/sh\necho "switch=$CARLEGID_DESKD_TRACE" >&2\nexec "{binary}" "$@"\n', encoding="utf-8")
    shown.chmod(0o755)
    trace = tmp_path / "trace.log"

    def run_once():
        client = deskd_client.DeskdClient.start(shown, display=":97", fallback=False)
        client.close()
    for value in ("", "relative/trace.log", str(tmp_path / "missing" / "trace.log")):
        monkeypatch.setenv(deskd_client.ENV_TRACE, value)
        run_once()
    assert not trace.exists() and not (tmp_path / "relative").exists()
    monkeypatch.setenv(deskd_client.ENV_TRACE, str(trace))
    run_once()
    run_once()
    assert trace.read_text(encoding="utf-8").splitlines() == ["switch=1", "switch=1"]


def test_a_resweep_after_the_client_closed_reads_the_last_page_and_raises_nothing(tmp_path):
    client, _log = start(tmp_path)
    readers = []
    client._fallback = SimpleNamespace(release_and_repeat=lambda read_page: readers.append(read_page) or 0,
                                       release=lambda page: 0, close=lambda: None)
    try:
        os.kill(client.process.pid, signal.SIGKILL)
        assert wait_for(lambda: bool(readers), 2.0)
        first = readers[0]()
    finally:
        client.close()
    assert readers[0]() == first, "the page unmapped by close(): the last one read stands"


# --------------------------------------------------------------------------- #
# The route and backends.py's hook
# --------------------------------------------------------------------------- #

def settings(tmp_path: Path):
    return SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=30, claim_wait_s=0),
                           paths=SimpleNamespace(data_dir=tmp_path / "data"))


async def open_session(tmp_path: Path):
    desk.set_chat("chat-deskd", True)
    scope = desk.SessionScope(apps=frozenset({"editor"}), kinds=frozenset({"click", "type", "key"}), minutes=5)
    return await desk.open_session(settings(tmp_path), desk.Requester(desk.LOCAL_OWNER, "chat-deskd"), scope)


@pytest.fixture
def today(monkeypatch):
    """Today's path, recorded instead of run (nothing reaches xdotool)."""
    calls = []

    async def run(*argv, timeout_s):
        calls.append(argv)
        return 0, "today"
    monkeypatch.setattr(backends, "_run", run)
    monkeypatch.setattr(backends, "desktop_backend", lambda: backends.XDOTOOL)
    monkeypatch.setenv("DISPLAY", ":97")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    return calls


def test_without_a_session_the_tools_keep_todays_path_and_import_nothing(monkeypatch, today):
    monkeypatch.delitem(sys.modules, deskd_route.SESSION_MODULE)
    monkeypatch.delitem(sys.modules, "engine.tools.desktop.deskd_route")
    assert asyncio.run(backends.click(5, 6, "1", False, 10)) == (0, "today")
    assert asyncio.run(backends.press_keys("ctrl+s", 10)) == (0, "today")
    assert len(today) == 2 and "engine.tools.desktop.deskd_route" not in sys.modules


def test_a_session_without_the_helper_built_keeps_todays_path(tmp_path, monkeypatch, today):
    monkeypatch.setenv(deskd_client.ENV_BINARY, str(tmp_path / "not-built"))

    async def scenario():
        session = await open_session(tmp_path)
        result = await backends.type_text("abc", 10)
        return session, result
    session, result = asyncio.run(scenario())
    assert result == (0, "today") and len(today) == 1
    assert "not built" in deskd_route.why_not(session.id)


def test_during_a_session_the_input_goes_to_the_helper_and_a_cancel_stops_it(tmp_path, monkeypatch, today):
    binary, log = fake_binary(tmp_path, "slow_action")
    monkeypatch.setenv(deskd_client.ENV_BINARY, str(binary))

    async def scenario():
        session = await open_session(tmp_path)
        call = asyncio.create_task(backends.type_text("a long text", 10))
        assert await asyncio.to_thread(wait_for, lambda: bool(actions(log)) or log.exists(), 3.0)
        await asyncio.sleep(0.2)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        handle = deskd_route.handle_for(session.id)
        return session, handle
    session, handle = asyncio.run(scenario())
    assert today == []                                              # nothing went to today's path
    assert handle.stops and not handle.stops[0].fallback            # STOP sent before the call ended
    assert wait_for(lambda: [entry["status"] for entry in actions(log)] == [proto.STOPPED])
    process = handle.client.process
    session.end(reason="test")                                      # the session's end ends its helper
    assert deskd_route.handle_for(session.id) is None
    assert wait_for(lambda: process.poll() is not None, 3.0)


def test_a_click_through_the_hook_reports_the_helpers_answer(tmp_path, monkeypatch, today):
    binary, log = fake_binary(tmp_path)
    monkeypatch.setenv(deskd_client.ENV_BINARY, str(binary))

    async def scenario():
        await open_session(tmp_path)
        return await backends.click(40, 50, "3", True, 10)
    assert asyncio.run(scenario()) == (0, "")
    click = actions(log)[0]
    x, y, _observation, button, count, _hold, _gap = proto.CLICK_BODY.unpack(bytes.fromhex(click["body"]))
    assert (click["kind"], x, y, button, count) == ("click", 40, 50, 3, 2) and today == []


# --------------------------------------------------------------------------- #
# The doctor and the build status
# --------------------------------------------------------------------------- #

def test_the_doctor_row_exists_only_while_the_desktop_agent_is_on(tmp_path, monkeypatch):
    from engine.maintenance.doctor_capabilities import desktop_helper_check

    off = SimpleNamespace(settings=SimpleNamespace(desktop_agent=SimpleNamespace(enabled=False)))
    assert desktop_helper_check(off) is None
    on = SimpleNamespace(settings=SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True)))
    monkeypatch.setenv(deskd_client.ENV_BINARY, str(tmp_path / "absent"))
    row = desktop_helper_check(on)
    assert row["status"] == "info" and row["detail"] == "Not built yet" and "build_deskd.py" in row["hint"]
    binary, _log = fake_binary(tmp_path)                            # answers no --version: not usable
    monkeypatch.setenv(deskd_client.ENV_BINARY, str(binary))
    assert desktop_helper_check(on)["status"] == "warn"


def test_the_source_hash_follows_the_helpers_sources(tmp_path):
    from engine.tools.desktop import deskd_build

    crate = tmp_path / "crate"
    (crate / "src").mkdir(parents=True)
    for name in ("Cargo.toml", "Cargo.lock", "src/main.rs"):
        (crate / name).write_text(name, encoding="utf-8")
    before = deskd_build.source_hash(crate)
    assert deskd_build.source_hash(crate) == before
    (crate / "src" / "main.rs").write_text("changed", encoding="utf-8")
    assert deskd_build.source_hash(crate) != before
    assert deskd_build.source_hash() == deskd_build.source_hash(deskd_build.CRATE)
