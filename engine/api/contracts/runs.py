"""
Response contracts of a chat's run records (engine/api/routes/chat/runs.py) beyond the run list and page
(chat.RunList / RunView): the trace mode, imported task states, reproductions and the votes on a turn's kind.
The run, bundle and task-state downloads are files.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class TaskStateImported(Contract):
    conversation_id: str
    run_id: str                  # the imported run, resumable with Continue


class TraceMode(Contract):
    """The chat's trace mode (off | errors | always), null when it follows the default."""

    mode: str | None
    default: str | None = None   # agent.trace (GET only)


class Reproduction(Contract):
    """The same request started in a new chat (start_reproduction): what may differ from the original run."""

    conversation_id: str
    warnings: list[str]
    checkpoint: Any              # the original run's restore point, null without one
    options: dict[str, Any]


class TurnKindVotes(Contract):
    enabled: bool
    votes: dict[str, str]        # run id -> up | down


class TurnKindVote(Contract):
    vote: str | None             # up | down, null when undone
    kind: str                    # conversation | coding: the kind shown
    labelled_kind: str | None
