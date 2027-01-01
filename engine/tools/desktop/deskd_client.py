"""
The engine side of carlegid-deskd, the desktop helper (docs/DESKD.md): spawn, handshake, actions, stop, and the
watchdog that releases everything itself when the helper hangs or dies. Imported only when a desktop session starts
the helper (deskd_route.py); nothing here runs while desktop_agent is off.

  DeskdClient.start()   two SOCK_SEQPACKET socketpairs (ctl, act) and two memfds (the held page, the frame ring)
                        made BEFORE the spawn and inherited by the helper: no filesystem socket, no listener. A 32-byte
                        random token is written in the held page; the helper echoes it in HELLO with its pid
                        (compared with the child's) and checks that the peer of ctl is its parent, of its own user
  epoch                 every action is stamped with the epoch current when it was DECIDED: a STOP or a takeover bumps
                        the helper's epoch first, so anything older is refused without touching X
  stop()                synchronous, never waits for the event loop: STOP on ctl, STOP_ACK once the server has
                        processed every release; no ack within 20 ms = a hang: SIGKILL, then the engine's own release
                        (deskd_release.py) from the held page
  watchdog              PING every 100 ms (every 20 ms while the held page lists a held input); a PING unanswered
                        for 50 ms with nothing pending on the socket = a hang (same response). EOF on ctl = the helper died:
                        the same release, at once
  capture()             FRAME: the pixels are already in the shared ring (BGRX, zero copy: frame_view()); UNCHANGED:
                        nothing changed on screen since the last frame (DAMAGE), nothing was grabbed
"""

from __future__ import annotations

import asyncio
import hmac
import mmap
import os
import secrets
import select
import signal
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from engine.tools.desktop import deskd_proto as proto

BINARY_NAME = "carlegid-deskd"
ENV_BINARY = "CARLEGID_DESKD_BIN"
HELLO_TIMEOUT_S = 3.0
STOP_ACK_TIMEOUT_S = 0.020
PONG_TIMEOUT_S = 0.050
PING_IDLE_S, PING_HOLDING_S = 0.100, 0.020
PING_TICK_S = 0.005                                   # the watchdog's own clock
RING_SLOTS = 3
DEFAULT_RING = (3840, 2160)
KEPT_ENV = ("DISPLAY", "XAUTHORITY", "LANG", "LC_ALL", "XDG_RUNTIME_DIR")
ENV_TRACE = "CARLEGID_DESKD_TRACE"                    # an absolute file: the helper's takeover diagnostics go there


def _trace_file():
    """CARLEGID_DESKD_TRACE=/abs/file (off by default): the helper's stderr, where it writes one JSON line per foreign-
    XTest takeover (docs/DESKD.md §5). Unset, relative or unwritable: no trace."""
    value = os.environ.get(ENV_TRACE, "")
    try:
        return open(value, "ab", buffering=0) if os.path.isabs(value) else None  # noqa: SIM115 - the child's stderr
    except OSError:
        return None


class DeskdError(RuntimeError):
    """The helper could not start, answered wrongly or is gone."""


def default_path() -> Path:
    """Where scripts/install/build_deskd.py puts the binary: per user, never in the repository."""
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "carlegid" / "deskd" / BINARY_NAME


def binary_path() -> Path | None:
    """The helper's binary when it is built and executable here (CARLEGID_DESKD_BIN overrides the place)."""
    path = Path(os.environ.get(ENV_BINARY) or default_path())
    return path if path.is_file() and os.access(path, os.X_OK) else None


@dataclass(frozen=True)
class Hello:
    minor: int
    caps: int
    pid: int
    build: str
    xtest_keyboard: int
    xtest_pointer: int
    width: int
    height: int
    epoch: int

    def has(self, name: str) -> bool:
        return bool(self.caps & proto.CAPS[name])


@dataclass(frozen=True)
class Reply:
    status: int
    count: int
    text: str
    epoch: int
    mono_ns: int

    @property
    def ok(self) -> bool:
        return self.status == proto.OK

    def describe(self) -> str:
        return f"{proto.STATUS_NAMES.get(self.status, self.status)}: {self.text}".rstrip(": ")


@dataclass(frozen=True)
class Frame:
    slot: int
    seq: int
    width: int
    height: int
    stride: int
    offset: int
    layout_gen: int
    dirty: tuple[int, int, int, int]
    grab_us: int
    x: int = 0                                          # where the grabbed rectangle starts on the screen
    y: int = 0


@dataclass(frozen=True)
class Unchanged:
    seq: int


@dataclass(frozen=True)
class StopAck:
    epoch: int
    released: int
    partial: bool
    requested_ns: int
    received_ns: int                # the helper read the STOP
    done_ns: int                    # the server had processed every release (helper's monotonic clock)
    acked_ns: int                   # the engine had the ack
    fallback: bool = False          # no ack in time: the engine released by itself


@dataclass(frozen=True)
class Takeover:
    kind: str
    source: int
    seen_ns: int
    done_ns: int
    server_time: int
    released: int
    partial: bool
    epoch: int
    received_ns: int


@dataclass
class Events:
    takeovers: list[Takeover] = field(default_factory=list)
    deadman: list[tuple[int, int]] = field(default_factory=list)
    fallback_releases: list[tuple[str, int, int]] = field(default_factory=list)   # (why, started ns, done ns)


class DeskdClient:
    def __init__(self):
        self.process: subprocess.Popen | None = None
        self.hello: Hello | None = None
        self.epoch = 0
        self.paused = False
        self.dead = ""                                   # why the helper is gone ("" = alive)
        self.events = Events()
        self.on_takeover: Callable[[Takeover], None] | None = None
        self._ctl = self._act = None
        self._held = self._frames = None
        self._held_fd = self._frames_fd = -1
        self._seq = 0
        self._seq_lock = threading.Lock()
        self._act_lock: asyncio.Lock | None = None
        self._waiters: dict[int, tuple[threading.Event, list]] = {}
        self._last_pong = 0
        self._closing = False
        self._fallback = None
        self._threads: list[threading.Thread] = []
        self.started_ns = self.hello_ns = 0

    # ------------------------------------------------------------------ start
    @classmethod
    def start(cls, binary: Path, *, display: str | None = None, ring: tuple[int, int] | None = None,
              fallback: bool = True, stderr=subprocess.DEVNULL) -> "DeskdClient":
        """Spawns the helper and waits for its HELLO (blocking: call it through asyncio.to_thread)."""
        client = cls()
        try:
            client._spawn(Path(binary), display or os.environ.get("DISPLAY", ""), ring or DEFAULT_RING, stderr)
            if fallback:
                from engine.tools.desktop.deskd_release import XlibFallback

                candidate = XlibFallback(display or os.environ.get("DISPLAY", ""))
                client._fallback = candidate if candidate.open() else None
        except BaseException:
            client.close(kill=True)
            raise
        return client

    def _spawn(self, binary: Path, display: str, ring: tuple[int, int], stderr) -> None:
        if not display:
            raise DeskdError("no X display (DISPLAY): the helper drives X11 / XWayland only")
        ctl, ctl_child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        act, act_child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self._ctl, self._act = ctl, act
        self._held_fd = memfd("carlegid-deskd-held")
        os.ftruncate(self._held_fd, proto.PAGE)
        slot = (ring[0] * ring[1] * 4 + 4095) & ~4095
        self._frames_fd = memfd("carlegid-deskd-frames")
        os.ftruncate(self._frames_fd, slot * RING_SLOTS)          # sparse: pages exist only once written
        self._seal(self._held_fd)
        self._seal(self._frames_fd)
        self._held = mmap.mmap(self._held_fd, proto.PAGE, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        self._frames = mmap.mmap(self._frames_fd, slot * RING_SLOTS, mmap.MAP_SHARED, mmap.PROT_READ)
        token = secrets.token_bytes(32)
        proto.prepare_page(self._held, token, (ring[0], ring[1], RING_SLOTS))
        env = {key: os.environ[key] for key in KEPT_ENV if os.environ.get(key)}
        env["DISPLAY"] = display
        trace = _trace_file() if stderr is subprocess.DEVNULL else None
        if trace is not None:
            env[ENV_TRACE], stderr = "1", trace
        passed = (ctl_child.fileno(), act_child.fileno(), self._held_fd, self._frames_fd)
        argv = [str(binary), "--ctl", str(passed[0]), "--act", str(passed[1]), "--held", str(passed[2]),
                "--frames", str(passed[3])]
        self.started_ns = time.monotonic_ns()
        try:
            self.process = subprocess.Popen(argv, pass_fds=passed, env=env, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=stderr, close_fds=True)
        finally:
            ctl_child.close()
            act_child.close()
            if trace is not None:
                trace.close()                         # the child has its own copy
        self._handshake(token)
        act.setblocking(False)
        for target, name in ((self._read_ctl, "deskd-ctl"), (self._watchdog, "deskd-watchdog")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    @staticmethod
    def _seal(fd: int) -> None:
        import fcntl

        try:                                              # neither side can resize the shared memory under the other
            fcntl.fcntl(fd, getattr(fcntl, "F_ADD_SEALS", 1033), getattr(fcntl, "F_SEAL_SHRINK", 2)
                        | getattr(fcntl, "F_SEAL_GROW", 4))
        except OSError:
            pass

    def _handshake(self, token: bytes) -> None:
        deadline = time.monotonic() + HELLO_TIMEOUT_S
        while True:
            left = deadline - time.monotonic()
            ready, _, _ = select.select([self._ctl], [], [], max(0.0, left))
            if not ready:
                raise DeskdError(f"no HELLO from the helper within {HELLO_TIMEOUT_S:.0f} s "
                                 f"(exit code {self.process.poll() if self.process else None})")
            data = self._ctl.recv(proto.CTL_MAX)
            if not data:
                raise DeskdError(f"the helper exited before HELLO (exit code {self.process.wait(timeout=1)})")
            decoded = proto.decode(data)
            if decoded and decoded[0].kind == proto.HELLO:
                break
        header, body = decoded
        minor, _pad, caps, pid, echoed, build, keyboard, pointer, width, height = proto.HELLO_BODY.unpack_from(body)
        if not hmac.compare_digest(echoed, token):
            raise DeskdError("the helper did not echo this session's token: refused")
        if pid != self.process.pid:
            raise DeskdError("HELLO came from another process than the one spawned: refused")
        self.hello = Hello(minor, caps, pid, build.rstrip(b"\0").decode(errors="replace"), keyboard, pointer, width,
                           height, header.epoch)
        self.epoch = header.epoch
        self.hello_ns = time.monotonic_ns()
        self._last_pong = self.hello_ns

    @property
    def cold_start_ms(self) -> float:
        return round((self.hello_ns - self.started_ns) / 1e6, 3)

    # ------------------------------------------------------------------ ctl
    def _next_seq(self) -> int:
        with self._seq_lock:
            self._seq = (self._seq + 1) & 0xFFFFFFFF or 1
            return self._seq

    def _send_ctl(self, kind: int, wait: bool = False) -> tuple[int, threading.Event | None, list]:
        seq = self._next_seq()
        event, box = (threading.Event(), []) if wait else (None, [])
        if event is not None:
            self._waiters[seq] = (event, box)
        try:
            self._ctl.send(proto.encode(kind, seq, self.epoch))
        except OSError:
            self._waiters.pop(seq, None)
            raise DeskdError("the helper's control socket is closed") from None
        return seq, event, box

    def _read_ctl(self) -> None:
        while True:
            try:
                data = self._ctl.recv(proto.CTL_MAX)
            except OSError:
                data = b""
            if not data:
                if not self._closing and not self.dead:
                    self._gone("the helper exited (control socket closed)", kill=False)
                return
            received = time.monotonic_ns()
            decoded = proto.decode(data)
            if decoded is None:
                continue
            header, body = decoded
            if header.kind == proto.PONG:
                self._last_pong = received
                _held, paused, _ns = proto.PONG_BODY.unpack_from(body)
                self.paused = bool(paused)
            elif header.kind == proto.TAKEOVER:
                kind, partial, source, seen, done, server_time, count = proto.TAKEOVER_BODY.unpack_from(body)
                takeover = Takeover(proto.TAKEOVER_KINDS.get(kind, str(kind)), source, seen, done, server_time,
                                    count, bool(partial), header.epoch, received)
                self.epoch, self.paused = header.epoch, True
                self.events.takeovers.append(takeover)
                if self.on_takeover is not None:
                    self.on_takeover(takeover)
            elif header.kind == proto.DEADMAN:
                self.epoch, self.paused = header.epoch, True
                self.events.deadman.append(proto.DEADMAN_BODY.unpack_from(body))
            elif header.kind in (proto.STOP_ACK, proto.RESUMED, proto.BYE):
                if header.kind in (proto.STOP_ACK, proto.RESUMED):
                    self.epoch = header.epoch
                if header.kind == proto.RESUMED:
                    self.paused = False
                waiter = self._waiters.pop(header.seq, None)
                if waiter is not None:
                    waiter[1].append((header, body, received))
                    waiter[0].set()

    def _watchdog(self) -> None:
        """One PING outstanding at a time, a fresh one as soon as it is answered and the period has passed: a hang is
        a PING unanswered for 50 ms with nothing pending on the socket (so a late reader is never taken for it)."""
        sent = 0
        while not self._closing and not self.dead:
            try:
                holding = bool(proto.read_page(self._held).held)
            except (TypeError, ValueError):               # closed meanwhile
                return
            time.sleep(PING_TICK_S)
            if self._closing or self.dead:
                return
            now = time.monotonic_ns()
            if sent and self._last_pong < sent:           # still outstanding
                if now - sent < PONG_TIMEOUT_S * 1e9:
                    continue
                pending, _, _ = select.select([self._ctl], [], [], 0)
                if pending:
                    continue                              # the answer is there: our reader is late, not the helper
                self._gone("the helper did not answer a PING within 50 ms (hung)", kill=True)
                return
            if sent and now - sent < (PING_HOLDING_S if holding else PING_IDLE_S) * 1e9:
                continue
            sent = time.monotonic_ns()
            try:
                self._send_ctl(proto.PING)
            except DeskdError:
                return

    def _gone(self, why: str, kill: bool) -> None:
        """The helper hung or died: kill it, then release everything from the held page on our own connection."""
        if self.dead:
            return
        self.dead = why
        started = time.monotonic_ns()
        if kill and self.process is not None and self.process.poll() is None:
            try:
                os.kill(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self._fallback is not None and self._held is not None:
            self._fallback.release_and_repeat(self._page_reader())
        self.events.fallback_releases.append((why, started, time.monotonic_ns()))

    def _page_reader(self) -> Callable[[], proto.PageView]:
        """The page for the delayed re-sweeps, read each time; once close() has unmapped it, the last one read."""
        held, last = self._held, []

        def read() -> proto.PageView:
            try:
                last[:] = [proto.read_page(held)]
            except (TypeError, ValueError):                # unmapped by close()
                if not last:
                    raise
            return last[0]
        return read

    def page(self) -> proto.PageView:
        return proto.read_page(self._held)

    # ------------------------------------------------------------------ stop
    def stop(self, timeout_s: float = STOP_ACK_TIMEOUT_S) -> StopAck:
        """The priority stop: synchronous, callable from any thread. Returns once the X server has processed every
        release (or the engine released by itself after a hang)."""
        requested = time.monotonic_ns()
        if self.dead:
            return StopAck(self.epoch, 0, True, requested, 0, 0, time.monotonic_ns(), fallback=True)
        try:
            _seq, event, box = self._send_ctl(proto.STOP, wait=True)
        except DeskdError:
            self._gone("the helper's control socket is closed", kill=True)
            return StopAck(self.epoch, 0, True, requested, 0, 0, time.monotonic_ns(), fallback=True)
        if event.wait(timeout_s):
            header, body, acked = box[0]
            released, partial, _pad, received, done = proto.STOP_ACK_BODY.unpack_from(body)
            return StopAck(header.epoch, released, bool(partial), requested, received, done, acked)
        self._gone("no STOP_ACK within 20 ms (hung)", kill=True)
        done = self.events.fallback_releases[-1][2] if self.events.fallback_releases else time.monotonic_ns()
        return StopAck(self.epoch, 0, True, requested, 0, done, time.monotonic_ns(), fallback=True)

    def resume(self, timeout_s: float = 0.5) -> bool:
        """Only on an explicit decision (the owner's): never automatic."""
        _seq, event, _box = self._send_ctl(proto.RESUME, wait=True)
        return event.wait(timeout_s)

    # ------------------------------------------------------------------ actions
    async def _request(self, kind: int, body: bytes, epoch: int | None = None) -> tuple[proto.Header, bytes]:
        if self.dead:
            raise DeskdError(f"the desktop helper is gone: {self.dead}")
        if self._act_lock is None:
            self._act_lock = asyncio.Lock()
        loop = asyncio.get_running_loop()
        async with self._act_lock:
            seq = self._next_seq()
            await loop.sock_sendall(self._act, proto.encode(kind, seq, self.epoch if epoch is None else epoch, body))
            while True:
                data = await loop.sock_recv(self._act, proto.ACT_MAX)
                if not data:
                    raise DeskdError("the desktop helper closed its action socket")
                decoded = proto.decode(data)
                if decoded is not None and decoded[0].seq == seq:
                    return decoded                        # an older reply (a cancelled call's) is skipped

    async def _done(self, kind: int, body: bytes, epoch: int | None) -> Reply:
        header, payload = await self._request(kind, body, epoch)
        status, _pad, count, _detail, _server, mono = proto.DONE_BODY.unpack_from(payload)
        return Reply(status, count, payload[proto.DONE_BODY.size:].decode(errors="replace"), header.epoch, mono)

    async def move(self, x: int, y: int, observation: int = 0, epoch: int | None = None) -> Reply:
        return await self._done(proto.MOVE, proto.MOVE_BODY.pack(x, y, observation), epoch)

    async def click(self, x: int, y: int, button: int = 1, count: int = 1, hold_ms: int = 8, gap_ms: int = 30,
                    observation: int = 0, epoch: int | None = None) -> Reply:
        body = proto.CLICK_BODY.pack(x, y, observation, button, count, hold_ms, gap_ms)
        return await self._done(proto.CLICK, body, epoch)

    async def type_text(self, text: str, gap_ms: int = 2, settle_ms: int = 5, shift_return: bool = False,
                        epoch: int | None = None) -> Reply:
        """Doubled letters get a server-side gap of gap_ms (2 = one server timestamp tick at least); settle_ms is
        the wait after binding a scratch keysym (docs/DESKD.md §7.5)."""
        typed, reply = 0, None
        for chunk in _chunks(text, proto.ACT_MAX - 64):
            reply = await self._done(proto.TYPE, proto.TYPE_BODY.pack(gap_ms, settle_ms, int(shift_return), 0) + chunk,
                                     epoch)
            typed += reply.count
            if not reply.ok:
                break
        return Reply(reply.status, typed, reply.text, reply.epoch, reply.mono_ns)

    async def keys(self, combos: str, hold_ms: int = 0, epoch: int | None = None) -> Reply:
        return await self._done(proto.KEYS, proto.KEYS_BODY.pack(hold_ms, 0) + combos.encode("utf-8"), epoch)

    async def drag(self, start: tuple[int, int], end: tuple[int, int], button: int = 1, steps: int = 12,
                   duration_ms: int = 150, observation: int = 0, epoch: int | None = None) -> Reply:
        body = proto.DRAG_BODY.pack(start[0], start[1], end[0], end[1], observation, button, steps, duration_ms)
        return await self._done(proto.DRAG, body, epoch)

    async def scroll(self, x: int, y: int, dy: int, dx: int = 0, observation: int = 0,
                     epoch: int | None = None) -> Reply:
        return await self._done(proto.SCROLL, proto.SCROLL_BODY.pack(x, y, observation, dy, dx), epoch)

    async def capture(self, force: bool = False,
                      region: tuple[int, int, int, int] | None = None) -> Frame | Unchanged | Reply:
        """region (x, y, width, height) must lie wholly on the screen (else BAD_REQUEST: never widened, never
        clipped by the helper); None = the whole screen. UNCHANGED = nothing changed inside it since its last frame."""
        flags = (proto.CAPTURE_FORCE if force else 0) | (proto.CAPTURE_HAS_REGION if region is not None else 0)
        body = proto.CAPTURE_BODY.pack(flags) + (proto.CAPTURE_REGION.pack(*region) if region is not None else b"")
        header, payload = await self._request(proto.CAPTURE, body)
        if header.kind == proto.UNCHANGED:
            return Unchanged(proto.UNCHANGED_BODY.unpack_from(payload)[0])
        if header.kind == proto.FRAME:
            (slot, _format, _pad, seq, width, height, stride, offset, layout, dx, dy, dw, dh,
             grab_us) = proto.FRAME_BODY.unpack_from(payload)
            x = y = 0
            if len(payload) >= proto.FRAME_BODY.size + proto.FRAME_ORIGIN.size:     # (an older helper: the screen)
                x, y = proto.FRAME_ORIGIN.unpack_from(payload, proto.FRAME_BODY.size)
            return Frame(slot, seq, width, height, stride, offset, layout, (dx, dy, dw, dh), grab_us, x, y)
        status, _pad, count, _detail, _server, mono = proto.DONE_BODY.unpack_from(payload)
        return Reply(status, count, payload[proto.DONE_BODY.size:].decode(errors="replace"), header.epoch, mono)

    def frame_view(self, frame: Frame) -> memoryview:
        """The frame's BGRX pixels in the shared ring (no copy): valid until frame_done(frame)."""
        return memoryview(self._frames)[frame.offset:frame.offset + frame.stride * frame.height]

    async def frame_done(self, frame: Frame) -> None:
        await self._request(proto.FRAME_DONE, proto.FRAME_DONE_BODY.pack(frame.slot))

    async def state(self) -> dict:
        _header, payload = await self._request(proto.STATE, b"")
        values = proto.STATE_BODY.unpack_from(payload)
        names = ("rss_kb", "held", "scratch", "frames", "unchanged", "takeovers", "layout_gen", "paused",
                 "running", "ledger")
        return dict(zip(names, values))

    # ------------------------------------------------------------------ end
    def close(self, kill: bool = False, timeout_s: float = 0.5) -> None:
        """SHUTDOWN (the helper releases, restores and exits); killed when it does not go within timeout_s."""
        self._closing = True
        process = self.process
        if process is not None and process.poll() is None:
            if not kill and not self.dead:
                try:
                    self._ctl.send(proto.encode(proto.SHUTDOWN, self._next_seq(), self.epoch))
                except OSError:
                    pass
            try:
                process.wait(timeout=0 if kill else timeout_s)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
                if self._fallback is not None and self._held is not None:
                    self._fallback.release(proto.read_page(self._held))
        for sock in (self._ctl, self._act):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
        for thread in self._threads:
            thread.join(timeout=1)
        if self._fallback is not None:
            self._fallback.close()
        for memory in (self._held, self._frames):
            if memory is not None:
                try:
                    memory.close()
                except BufferError:                       # a frame view still alive: the GC unmaps it later
                    pass
        for fd in (self._held_fd, self._frames_fd):
            if fd >= 0:
                os.close(fd)
        self._held = self._frames = None
        self._held_fd = self._frames_fd = -1


def memfd(name: str) -> int:
    """An anonymous shared memory file (memfd_create; through libc when this Python was built without it)."""
    flags = 0x0001 | 0x0002                               # MFD_CLOEXEC | MFD_ALLOW_SEALING
    if hasattr(os, "memfd_create"):
        return os.memfd_create(name, flags)
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.memfd_create(name.encode(), flags)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "memfd_create failed")
    return fd


def _chunks(text: str, limit: int) -> list[bytes]:
    """The UTF-8 text in parts of at most `limit` bytes, never splitting a character ([b""] for no text)."""
    parts, current = [], bytearray()
    for char in text:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > limit:
            parts.append(bytes(current))
            current = bytearray()
        current += encoded
    parts.append(bytes(current))
    return parts


def version_of(binary: Path) -> str:
    """'carlegid-deskd 0.1.0 protocol 1.0' (no X needed), or '' when it does not run."""
    try:
        done = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def protocol_ok(version: str) -> bool:
    try:
        return int(version.split("protocol ")[1].split(".")[0]) == proto.PROTO_MAJOR
    except (IndexError, ValueError):
        return False

