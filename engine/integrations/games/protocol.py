"""
The wire protocol of the CarlEgid bridge (protocol 1, godot_addon/carlegid_bridge/bridge.gd): JSON lines, one request
and one answer at a time, each answer carrying its request's id.

    request(cmd, id, **fields) -> dict     a request the bridge understands (anything else is refused HERE, before it
                                           is sent: the bridge refuses it too)
    encode(message) -> bytes               one line
    bridge_line(text, prefixed) -> dict    an answer, None for any other line (the game's own printing)
    Limits                                 the caps of one run, given to the bridge in its environment
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

PROTOCOL = 1
PREFIX = "@@CARLEGID_BRIDGE "
# The only commands of the protocol: actions on the game's declared InputMap actions, time, and reading
COMMANDS = frozenset({"hello", "info", "observe", "press", "release", "hold", "step", "pause", "time_scale", "reset",
                      "quit"})
ACTION_COMMANDS = frozenset({"press", "release", "hold"})
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class ProtocolError(ValueError):
    """A request outside the protocol, or an answer that is not one."""


# --------------------------------------------------------------------------------------------------------------- #
# Limits of one run (the bridge clamps them again on its side)
# --------------------------------------------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Limits:
    max_step_frames: int = 600
    max_episode_frames: int = 36000
    max_commands_per_second: int = 200
    max_line_bytes: int = 8192
    frame_width: int = 160

    @classmethod
    def from_settings(cls, games) -> "Limits":
        return cls(max_step_frames=int(games.max_step_frames), max_episode_frames=int(games.max_episode_frames),
                   max_commands_per_second=int(games.max_commands_per_second))

    def tightened(self, declared: dict) -> "Limits":
        """The game's own declared limits may only lower these (as the bridge does)."""
        values = asdict(self)
        for key in ("max_step_frames", "max_episode_frames"):
            if isinstance(declared.get(key), (int, float)) and declared[key] >= 1:
                values[key] = min(values[key], int(declared[key]))
        return Limits(**values)

    def as_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


# --------------------------------------------------------------------------------------------------------------- #
# Requests and answers
# --------------------------------------------------------------------------------------------------------------- #

def request(cmd: str, request_id: int, **fields) -> dict:
    """A request of the protocol; ProtocolError for an unknown command or a malformed field."""
    if cmd not in COMMANDS:
        raise ProtocolError(f"not a command of the bridge: {cmd!r}")
    if cmd in ACTION_COMMANDS and not fields.get("all"):
        if not isinstance(fields.get("action"), str) or not NAME.match(fields["action"]):
            raise ProtocolError(f"{cmd}: an action name is needed")
    for key in ("frames",):
        if key in fields and (not isinstance(fields[key], int) or isinstance(fields[key], bool) or fields[key] < 1):
            raise ProtocolError(f"{cmd}: {key} must be a positive whole number")
    for key in ("strength", "value"):
        if key in fields and (not isinstance(fields[key], (int, float)) or isinstance(fields[key], bool)):
            raise ProtocolError(f"{cmd}: {key} must be a number")
    allowed = {"hello": {"token"}, "observe": {"tree", "frame"}, "press": {"action", "strength"},
               "release": {"action", "all"}, "hold": {"action", "strength", "frames", "observe", "tree", "frame"},
               "step": {"frames", "observe", "tree", "frame"}, "pause": {"paused"}, "time_scale": {"value"},
               "reset": {"tree", "frame"}}.get(cmd, set())
    unknown = set(fields) - allowed
    if unknown:
        raise ProtocolError(f"{cmd}: unknown fields {sorted(unknown)}")
    return {"id": int(request_id), "cmd": cmd, **fields}


def encode(message: dict) -> bytes:
    return (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")


def bridge_line(text: str, prefixed: bool) -> dict | None:
    """The bridge's message on this line, None for anything else (the game's own output, Godot's banner)."""
    text = text.strip()
    if prefixed:
        if not text.startswith(PREFIX):
            return None
        text = text[len(PREFIX):]
    try:
        message = json.loads(text)
    except ValueError:
        return None
    return message if isinstance(message, dict) else None
