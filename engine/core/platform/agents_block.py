"""
The Agents button of the chat (the owner, 2026-11-16: "poter premere e bloccarlo e diventa rosso"): a user blocks the
sub-agents for HIS CarlEgid, like the WEB button blocks his Internet (net_block.py). Red until he presses it again,
also after a restart; never another user's turns.

  what      for a blocked user's turns no sub-agent is started: the tools that start one (SPAWN_TOOLS: delegation,
            parallel delegation, the explorer, the arena, a team, a workflow, the container copies, a forked skill) are
            not offered, and refused at run time if called anyway (a fixed tool list, find_tools, the harness's own
            delegation, the Agent Gate's first move); the composer's "Try N approaches" answers normally. The model is
            told why (the turn note), so it says it instead of pretending it delegated.
  not       the agents already running are not stopped (there is no safe stop of a running sub-agent mid-task): the
            button only blocks new ones. The independent code reviewer of a coding turn (the turn's own verification)
            and the persons' own lives are not sub-agents of the user's request and keep running.
  stored    <data_dir>/agents_block.json {"users": [...]} (0600, written atomically), read again when its modification
            time changes (one stat at most every RECHECK_S seconds, so CarlEgid's other processes follow a press).
Nothing of the engine is imported here (engine.core stays at the bottom).
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

FILE_NAME = "agents_block.json"
RECHECK_S = 1.0
OWNER = "\x00owner"                     # a turn without a user is the framework owner's

# The tools that start a sub-agent (engine/tools/orchestration, engine/tools/personal/skills.py run_skill)
SPAWN_TOOLS = frozenset({"delegate_task", "delegate_parallel", "explore", "arena", "team_task", "run_workflow",
                         "container_task", "run_skill"})

REFUSAL = (
    "{tool} refused: it starts a sub-agent, and the user has blocked CarlEgid's agents with the Agents button (it is "
    "red). This is not an error: do not retry it or look for another way to delegate. Do the work yourself with your "
    "own tools, and if it really needs an agent, tell the user plainly, in their language, that the agents are blocked "
    "and that pressing the red Agents button under the chat box unblocks them.")
TURN_NOTE = (
    "Agents blocked: the user has blocked CarlEgid's sub-agents with the Agents button (it is red), so no agent, "
    "delegation, explorer, arena or team can be started in this turn. Do the work yourself with your own tools; never "
    "claim you delegated or that an agent is working. If the request asks for an agent, say in the user's language "
    "that the agents are blocked and that pressing the red Agents button under the chat box unblocks them.")

_lock = threading.Lock()
_state = {"path": None, "users": frozenset(), "mtime": None, "checked": 0.0, "owner": ""}


def configure(data_dir: str | os.PathLike | None, owner_id: str = "") -> None:
    """Where the state lives (the engine's data folder) and who the framework owner is (a turn without a user)."""
    with _lock:
        _state.update(path=Path(data_dir) / FILE_NAME if data_dir else None, mtime=None, checked=0.0,
                      users=frozenset(), owner=str(owner_id or ""))


def _who(user_id: str | None) -> str:
    return str(user_id) if user_id else (_state["owner"] or OWNER)


def _load(path: Path) -> frozenset[str]:
    try:
        return frozenset(str(item) for item in json.loads(path.read_text(encoding="utf-8")).get("users") or [] if item)
    except (OSError, ValueError, AttributeError):
        return frozenset()                               # unreadable: open, as before the button existed


def _users() -> frozenset[str]:
    now = time.monotonic()
    with _lock:
        path = _state["path"]
        if path is None or now - _state["checked"] < RECHECK_S:
            return _state["users"]
        _state["checked"] = now
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            _state.update(users=frozenset(), mtime=None)
            return _state["users"]
        if mtime != _state["mtime"]:
            _state.update(users=_load(path), mtime=mtime)
        return _state["users"]


def blocked_for(user_id: str | None) -> bool:
    """Did this user (None: the framework owner) block the sub-agents of his CarlEgid?"""
    return _who(user_id) in _users()


def set_blocked(user_id: str | None, on: bool) -> bool:
    """Press the button: saved at once (atomic, 0600), followed by every CarlEgid process. Returns the new state."""
    who = _who(user_id)
    with _lock:
        path = _state["path"]
    if path is None:
        raise RuntimeError("agents block not configured")
    users = set(_load(path))
    (users.add if on else users.discard)(who)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"users": sorted(users)}), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    with _lock:
        _state.update(users=frozenset(users), mtime=path.stat().st_mtime_ns, checked=time.monotonic())
    return who in users


def refusal(tool_name: str, user_id: str | None) -> str:
    """The refusal of a tool that starts a sub-agent for a blocked user ("" = allowed)."""
    if tool_name not in SPAWN_TOOLS or not blocked_for(user_id):
        return ""
    return REFUSAL.format(tool=tool_name)


def without_spawn_tools(tools: list, user_id: str | None) -> list:
    """The turn's tools without those that start a sub-agent, when this user blocked them (unchanged otherwise)."""
    if not blocked_for(user_id):
        return tools
    return [tool for tool in tools if getattr(tool, "name", "") not in SPAWN_TOOLS]


def turn_note(user_id: str | None) -> str:
    """The turn note of a blocked user ("" otherwise)."""
    return TURN_NOTE if blocked_for(user_id) else ""


__all__ = ["FILE_NAME", "REFUSAL", "SPAWN_TOOLS", "TURN_NOTE", "blocked_for", "configure", "refusal", "set_blocked",
           "turn_note", "without_spawn_tools"]
