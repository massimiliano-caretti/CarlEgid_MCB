"""
Response contracts of a chat's working state (engine/api/routes/chat/): the chats still working or interrupted, the
arena card, the code project's environments and the end of an isolated worktree. Streams (apply, terminal run) stay
untyped.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract
from engine.api.contracts.conversations import WorktreeState


class ActiveChats(Contract):
    conversation_ids: list[str]            # the caller's chats with a turn in progress


class StoppedChats(Contract):
    conversation_ids: list[str]            # the chats whose running turn was stopped now (every user's)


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
