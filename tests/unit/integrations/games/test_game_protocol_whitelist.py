"""
The bridge's protocol and the whitelist (F070, engine/integrations/games/protocol.py, whitelist.py): only the commands
of the protocol leave CarlEgid, only declared actions and observations are allowed, every refusal has its reason.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from engine.integrations.games import protocol, whitelist

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "games" / "flag_runner"


# --------------------------------------------------------------------------------------------------------------- #
# Protocol
# --------------------------------------------------------------------------------------------------------------- #

def test_requests_outside_the_protocol_are_refused_before_sending():
    for cmd in ("eval", "execute", "open_file", "http", "input_event", ""):
        with pytest.raises(protocol.ProtocolError):
            protocol.request(cmd, 1)
    with pytest.raises(protocol.ProtocolError):
        protocol.request("press", 1)                                   # no action
    with pytest.raises(protocol.ProtocolError):
        protocol.request("press", 1, action="jump; OS.execute")        # not a plain name
    with pytest.raises(protocol.ProtocolError):
        protocol.request("step", 1, frames=0)
    with pytest.raises(protocol.ProtocolError):
        protocol.request("step", 1, frames=True)
    with pytest.raises(protocol.ProtocolError):
        protocol.request("press", 1, action="jump", code="print(1)")    # an unknown field
    assert protocol.request("release", 2, all=True) == {"id": 2, "cmd": "release", "all": True}
    assert protocol.request("hold", 3, action="jump", frames=2) == {"id": 3, "cmd": "hold", "action": "jump",
                                                                     "frames": 2}


def test_lines_and_prefix():
    line = protocol.encode({"id": 1, "cmd": "observe"})
    assert line.endswith(b"\n") and json.loads(line) == {"id": 1, "cmd": "observe"}
    assert protocol.bridge_line(protocol.PREFIX + '{"id": 1, "ok": true}\n', prefixed=True) == {"id": 1, "ok": True}
    assert protocol.bridge_line('{"id": 1, "ok": true}', prefixed=True) is None          # the game's own printing
    assert protocol.bridge_line(protocol.PREFIX + "not json", prefixed=True) is None
    assert protocol.bridge_line("[1, 2]", prefixed=False) is None
    assert protocol.bridge_line('{"ok": false}', prefixed=False) == {"ok": False}


def test_a_game_may_only_tighten_the_limits():
    limits = protocol.Limits(max_step_frames=600, max_episode_frames=36000)
    tight = limits.tightened({"max_step_frames": 300, "max_episode_frames": 10 ** 9,
                              "max_commands_per_second": 10 ** 6})
    assert (tight.max_step_frames, tight.max_episode_frames, tight.max_commands_per_second) == (300, 36000, 200)
    assert json.loads(tight.as_json())["max_step_frames"] == 300


# --------------------------------------------------------------------------------------------------------------- #
# Whitelist
# --------------------------------------------------------------------------------------------------------------- #

def test_the_fixture_declaration_is_read_as_the_bridge_reads_it():
    declared, refusals = whitelist.load(FIXTURE)
    assert declared.actions == ("move_right", "move_left", "jump")
    assert not declared.allows("debug_teleport")                    # in the InputMap, not declared: refused
    assert declared.nodes == {"Player": ("position", "velocity"), "Flag": ("position",)}
    assert declared.state == ("reached_flag", "jumps", "on_floor", "wind")
    assert declared.scene_tree and declared.frame and declared.limits["max_step_frames"] == 300
    assert "node 'Player' property 'script': not readable" in refusals
    assert any("'../Outside'" in reason for reason in refusals)


def test_unsafe_or_unknown_entries_are_dropped_with_their_reason():
    declared, refusals = whitelist.parse({
        "protocol": 2, "actions": ["jump", "jump", "fly", "ui_accept", "x y", 7],
        "observations": {"nodes": {"/root/Main": ["position"], "A/../B": ["position"], "Enemy": ["owner", "hp"]},
                         "state": ["score", "bad key"], "frame": "yes"}}, input_actions=["jump"])
    assert declared.actions == ("jump", "ui_accept")                # Godot's own ui_* actions are in every InputMap
    assert declared.nodes == {"Enemy": ("hp",)}
    assert declared.state == ("score",) and declared.frame is False and declared.scene_tree is False
    text = " | ".join(refusals)
    for expected in ("protocol 2", "'fly': not in the game's InputMap", "'x y': not a plain name", "'/root/Main'",
                     "'A/../B'", "property 'owner'", "'bad key'"):
        assert expected in text
    assert whitelist.parse([1, 2])[0] == whitelist.Whitelist()


def test_input_actions_of_a_project_and_a_game_without_declaration(tmp_path):
    text = (FIXTURE / "project.godot").read_text(encoding="utf-8")
    assert whitelist.input_actions(text) == ["move_right", "move_left", "jump", "debug_teleport"]
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    declared, refusals = whitelist.load(tmp_path)
    assert declared is None and "declares no carlegid_bridge.json" in refusals[0]
    (tmp_path / "carlegid_bridge.json").write_text("{not json", encoding="utf-8")
    assert whitelist.load(tmp_path)[0] is None


def test_the_addon_refuses_what_the_python_side_refuses():
    """The bridge (GDScript) carries the same command set, denied properties and name rule as the Python side."""
    bridge = (Path(whitelist.__file__).parent / "godot_addon" / "carlegid_bridge" / "bridge.gd").read_text(
        encoding="utf-8")
    block = bridge.split("\tmatch command:\n", 1)[1].split("\t\t_:\n", 1)[0]
    handled = set(re.findall(r'^\t\t"(\w+)":', block, re.MULTILINE))
    assert handled | {"hello"} == set(protocol.COMMANDS)
    for name in whitelist.DENIED_PROPERTIES:
        assert f'"{name}"' in bridge
    assert protocol.NAME.pattern in bridge and protocol.PREFIX.strip() in bridge
    for forbidden in (r"OS\.execute", r"OS\.create_process", r"\bExpression\b", r"OS\.shell_open", r"HTTPRequest",
                      r"FileAccess\.open", r"\b(pre)?load\(", r"parse_input_event", r"DirAccess", r"\.call_deferred\(",
                      r"str_to_var", r"bytes_to_var"):
        assert not re.search(forbidden, bridge), forbidden
