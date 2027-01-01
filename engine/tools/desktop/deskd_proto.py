"""
The wire protocol and the held page of carlegid-deskd, the desktop helper (native/carlegid_deskd/src/proto.rs and
state.rs are the other side; docs/DESKD.md explains the design). Pure data: no I/O, nothing imported at start-up.

  HEADER        16 bytes, little-endian: magic "CE", protocol major, message type, flags, reserved, seq, epoch
  bodies        one fixed struct each (below), plus at most one UTF-8 string at the end
  held page     the 4 KiB shared page listing every input the helper holds down and its scratch keysyms: the
                engine reads it to release everything itself when the helper hangs
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"CE"
PROTO_MAJOR = 1
HEADER = struct.Struct("<2sBBHHII")
CTL_MAX, ACT_MAX = 256, 65536

# ctl
PING, STOP, RESUME, SHUTDOWN = 0x01, 0x02, 0x04, 0x05
HELLO, PONG, STOP_ACK, TAKEOVER, BYE, RESUMED, DEADMAN = 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87
# act
MOVE, CLICK, TYPE, KEYS, DRAG, SCROLL, CAPTURE, FRAME_DONE, STATE = 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18
DONE, FRAME, UNCHANGED, STATE_REPLY = 0x90, 0x91, 0x92, 0x93

OK, STALE_EPOCH, STOPPED, DRIFT, BAD_REQUEST, X_ERROR, UNSUPPORTED, PAUSED, STALE_OBSERVATION, BUSY = range(10)
STATUS_NAMES = {OK: "ok", STALE_EPOCH: "stale epoch", STOPPED: "stopped", DRIFT: "pointer drift",
                BAD_REQUEST: "bad request", X_ERROR: "X error", UNSUPPORTED: "unsupported", PAUSED: "paused",
                STALE_OBSERVATION: "stale observation", BUSY: "busy"}
TAKEOVER_KINDS = {1: "key", 2: "button", 3: "motion", 4: "escape", 5: "foreign_xtest"}
CAPS = {"xtest": 1, "xi2": 2, "shm": 4, "damage": 8, "randr": 16, "xkb": 32}

HELLO_BODY = struct.Struct("<HHII32s16sHHHH")
PONG_BODY = struct.Struct("<HHQ")
STOP_ACK_BODY = struct.Struct("<HBBQQ")
TAKEOVER_BODY = struct.Struct("<BBHQQIH")
DEADMAN_BODY = struct.Struct("<QH")
DONE_BODY = struct.Struct("<BBHIIQ")
FRAME_BODY = struct.Struct("<BBHIHHIQIhhHHI")
FRAME_ORIGIN = struct.Struct("<hh")          # after FRAME_BODY: where the grabbed rectangle starts on the screen
UNCHANGED_BODY = struct.Struct("<I")
STATE_BODY = struct.Struct("<IHHIIIIBBH")
MOVE_BODY = struct.Struct("<iiI")
CLICK_BODY = struct.Struct("<iiIBBHH")
TYPE_BODY = struct.Struct("<HHHH")
KEYS_BODY = struct.Struct("<HH")
DRAG_BODY = struct.Struct("<iiiiIBBH")
SCROLL_BODY = struct.Struct("<iiIhh")
CAPTURE_BODY = struct.Struct("<H")              # flags: 1 force, 2 a CAPTURE_REGION follows
CAPTURE_REGION = struct.Struct("<hhHH")         # x, y, width, height: wholly on the screen, else refused
CAPTURE_FORCE, CAPTURE_HAS_REGION = 1, 2
FRAME_DONE_BODY = struct.Struct("<B")


def encode(kind: int, seq: int, epoch: int, body: bytes = b"", flags: int = 0) -> bytes:
    return HEADER.pack(MAGIC, PROTO_MAJOR, kind, flags, 0, seq & 0xFFFFFFFF, epoch & 0xFFFFFFFF) + body


@dataclass(frozen=True)
class Header:
    kind: int
    flags: int
    seq: int
    epoch: int


def decode(data: bytes) -> tuple[Header, bytes] | None:
    """(header, body) of one datagram; None when it is not ours (magic, major, length)."""
    if len(data) < HEADER.size:
        return None
    magic, major, kind, flags, _reserved, seq, epoch = HEADER.unpack_from(data)
    if magic != MAGIC or major != PROTO_MAJOR:
        return None
    return Header(kind, flags, seq, epoch), data[HEADER.size:]


# --------------------------------------------------------------------------- #
# The held page (layout of native/carlegid_deskd/src/state.rs)
# --------------------------------------------------------------------------- #

PAGE = 4096
PAGE_MAGIC = b"CEDH"
PAGE_VERSION = 1
HELD_SLOTS, SCRATCH_SLOTS = 64, 16
KIND_KEY, KIND_BUTTON = 1, 2
FLAG_RUNNING = 2
OFF_TOKEN, OFF_PID, OFF_FLAGS, OFF_XTEST_KBD, OFF_XTEST_PTR = 8, 40, 44, 48, 52
OFF_HELD, OFF_SCRATCH, OFF_TOUCHED_KEYS, OFF_TOUCHED_BUTTONS = 64, 576, 960, 992
OFF_RING_W, OFF_RING_H, OFF_RING_SLOTS = 996, 1000, 1004


def prepare_page(buffer, token: bytes, ring: tuple[int, int, int]) -> None:
    """Written by the engine BEFORE the spawn: the helper refuses a page without it."""
    buffer[0:PAGE] = bytes(PAGE)
    buffer[0:4] = PAGE_MAGIC
    struct.pack_into("<I", buffer, 4, PAGE_VERSION)
    buffer[OFF_TOKEN:OFF_TOKEN + 32] = token
    struct.pack_into("<III", buffer, OFF_RING_W, *ring)


@dataclass(frozen=True)
class PageView:
    """What the engine needs to release everything by itself."""

    pid: int
    flags: int
    xtest_keyboard: int
    xtest_pointer: int
    held: list[tuple[int, int]]          # (kind, code), the most recent press first
    scratch: list[tuple[int, int]]       # (keycode, keysym)
    touched_keys: list[int]
    touched_buttons: list[int]


def read_page(buffer) -> PageView:
    pid, flags, keyboard, pointer = struct.unpack_from("<IIII", buffer, OFF_PID)
    entries = []
    for slot in range(HELD_SLOTS):
        value = struct.unpack_from("<Q", buffer, OFF_HELD + slot * 8)[0]
        if value:
            entries.append((value >> 32, value & 0xFF, (value >> 8) & 0xFF))
    held = [(kind, code) for _order, kind, code in sorted(entries, reverse=True)]
    scratch = []
    for index in range(SCRATCH_SLOTS):
        keycode, keysym = struct.unpack_from("<II", buffer, OFF_SCRATCH + index * 24)
        if keycode:
            scratch.append((keycode, keysym))
    bits = buffer[OFF_TOUCHED_KEYS:OFF_TOUCHED_KEYS + 32]
    touched = [code for code in range(256) if bits[code // 8] & (1 << (code % 8))]
    buttons_mask = struct.unpack_from("<I", buffer, OFF_TOUCHED_BUTTONS)[0]
    buttons = [button for button in range(32) if buttons_mask & (1 << button)]
    return PageView(pid, flags, keyboard, pointer, held, scratch, touched, buttons)
