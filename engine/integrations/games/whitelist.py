"""
What a game lets CarlEgid do and see: res://carlegid_bridge.json, read with the same rules as the bridge applies.

    {"protocol": 1,
     "actions": ["move_right", "jump"],                       the game's own InputMap actions a client may press
     "observations": {"scene_tree": true,                     a summary of the current scene's nodes
                      "nodes": {"Player": ["position"]},      node path (relative, no "..") -> readable properties
                      "state": ["score"],                     keys of the state the game publishes
                      "frame": false},                        a downscaled frame (only with a renderer)
     "limits": {"max_step_frames": 300}}                      the game may only tighten CarlEgid's caps

Everything not declared is refused; an entry that breaks a rule is dropped with its reason (`refusals`). A game
without the file is never controlled: the owner may give the declaration for it (written into the scratch copy).

    parse(data, input_actions) -> (Whitelist, refusals)
    load(project) -> (Whitelist | None, refusals)
    input_actions(project_godot_text) -> list of the InputMap action names
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from engine.integrations.games.protocol import NAME

FILE = "carlegid_bridge.json"
DENIED_PROPERTIES = frozenset({"script", "owner", "multiplayer", "scene_file_path"})
MAX_PATH = 128
BUILT_IN = "ui_"                 # Godot's own actions (ui_accept, ui_left...): in every InputMap, not in project.godot


@dataclass(frozen=True)
class Whitelist:
    actions: tuple[str, ...] = ()
    scene_tree: bool = False
    nodes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    state: tuple[str, ...] = ()
    frame: bool = False
    limits: dict = field(default_factory=dict)

    def allows(self, action: str) -> bool:
        return action in self.actions

    def as_dict(self) -> dict:
        return {"actions": list(self.actions), "scene_tree": self.scene_tree,
                "nodes": {path: list(props) for path, props in self.nodes.items()}, "state": list(self.state),
                "frame": self.frame}


# --------------------------------------------------------------------------------------------------------------- #
# Reading the declaration
# --------------------------------------------------------------------------------------------------------------- #

def _strings(value) -> list:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _node_path_problem(path: str) -> str:
    if not path or len(path) > MAX_PATH:
        return "empty or too long"
    if path.startswith("/") or ".." in path.split("/"):
        return "only paths inside the current scene"
    return ""


def parse(data: object, input_actions: list[str] | None = None) -> tuple[Whitelist, list[str]]:
    """The whitelist of a declaration and the reasons of every entry dropped. input_actions: the project's InputMap
    (None = not checked here; the bridge checks InputMap at run time)."""
    refusals: list[str] = []
    if not isinstance(data, dict):
        return Whitelist(), ["the declaration is not a JSON object"]
    if data.get("protocol", 1) != 1:
        refusals.append(f"protocol {data.get('protocol')!r} is not 1: read as protocol 1")
    actions: list[str] = []
    for action in _strings(data.get("actions")):
        if not NAME.match(action):
            refusals.append(f"action {action!r}: not a plain name")
        elif input_actions is not None and action not in input_actions and not action.startswith(BUILT_IN):
            refusals.append(f"action {action!r}: not in the game's InputMap")
        elif action not in actions:
            actions.append(action)
    observations = data.get("observations") if isinstance(data.get("observations"), dict) else {}
    nodes: dict[str, tuple[str, ...]] = {}
    declared = observations.get("nodes") if isinstance(observations.get("nodes"), dict) else {}
    for path, properties in declared.items():
        problem = _node_path_problem(str(path))
        if problem:
            refusals.append(f"node {path!r}: {problem}")
            continue
        kept = []
        for prop in _strings(properties):
            if not NAME.match(prop) or prop in DENIED_PROPERTIES:
                refusals.append(f"node {path!r} property {prop!r}: not readable")
            else:
                kept.append(prop)
        nodes[str(path)] = tuple(kept)
    state = []
    for key in _strings(observations.get("state")):
        if NAME.match(key):
            state.append(key)
        else:
            refusals.append(f"state key {key!r}: not a plain name")
    limits = data.get("limits") if isinstance(data.get("limits"), dict) else {}
    return Whitelist(actions=tuple(actions), scene_tree=observations.get("scene_tree") is True, nodes=nodes,
                     state=tuple(state), frame=observations.get("frame") is True, limits=dict(limits)), refusals


def input_actions(project_godot: str) -> list[str]:
    """The action names of the [input] section of a project.godot."""
    names, inside = [], False
    for line in project_godot.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            inside = stripped == "[input]"
            continue
        if inside and "={" in stripped and not stripped.startswith((";", "#")):
            names.append(stripped.split("=", 1)[0].strip().strip('"'))
    return names


def load(project: Path) -> tuple[Whitelist | None, list[str]]:
    """The project's declaration (None when it has none or it cannot be read), checked against its InputMap."""
    path = Path(project) / FILE
    if not path.is_file():
        return None, [f"the game declares no {FILE}: it cannot be controlled (the owner may give the declaration)"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        godot = (Path(project) / "project.godot").read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return None, [f"{FILE} cannot be read: {exc}"]
    return parse(data, input_actions(godot))
