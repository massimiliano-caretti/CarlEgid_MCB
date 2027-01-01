"""
Response contracts of a chat's working state (engine/api/routes/chat/): the chats still working or interrupted, the
arena card, the code project's environments and the end of an isolated worktree. Streams (apply, terminal run) stay
untyped.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number
from engine.api.contracts.conversations import WorktreeState


class ActiveChats(Contract):
    conversation_ids: list[str]            # the caller's chats with a turn in progress


class StoppedChats(Contract):
    conversation_ids: list[str]            # the chats whose running turn was stopped now (every user's)


class AgentSession(Contract):
    """One running session of the agents board (engine/agents/chat/agent_sessions.py)."""

    conversation_id: str
    title: str
    state: str                             # running | queued | waiting (a permission waits for the person)
    model: str
    activity: dict[str, Any]               # phase, tool, label, detail, step, elapsed_s, output_tokens, context...
    agents: int                            # sub-agents running in it
    diff: dict[str, Any] | None            # {files, insertions, deletions, counted}; None before its first edit
    permissions: list[dict[str, Any]]      # the undecided permission_request events, without the arguments
    batch: dict[str, Any] | None           # the `carlegid batch` item it is: {id, title, n, branch, state}


class AgentSessions(Contract):
    """GET /api/agent-sessions: the caller's running sessions (the agents board, PC-3.5)."""

    now: Number                            # the engine's clock (seconds)
    sessions: list[AgentSession]
    batches: list[dict[str, Any]] | None   # the owner's `carlegid batch` runs with their counts; None otherwise


class Busy(Contract):
    busy: bool


class InterruptedChats(Contract):
    conversations: list[dict[str, Any]]    # turn_journal infos + title, most recent first


class ArenaState(Contract):
    """An arena / delegation / team record for its chat card (engine/coding/strategies/arena.py ArenaRecord.public)."""

    id: str
    conversation_id: str
    project_root: str
    task: str
    kind: str                              # arena | delegate | team
    status: str
    attempts: list[dict[str, Any]]         # ranked, without the file contents
    best_attempt: int | None
    validated: bool | None
    switchable: bool
    merge_with: list[str] = []             # the chat's other runs ready to merge with it (GET only)


class ProjectEnvironments(Contract):
    """The code project's .carlegid/environment.yaml and its environments' state (routes/chat/environments.py)."""

    file: str
    text: str
    environments: list[dict[str, Any]]
    error: str                             # "" when the file is usable
    isolation: dict[str, Any]              # {container_engine, bubblewrap}


class WorktreeOutcome(Contract):
    """A merge or discard of the chat's worktree (engine/coding/workspace/chat_worktree.py) and the state after."""

    state: WorktreeState
