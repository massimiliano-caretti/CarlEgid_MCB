"""
Response contracts of a chat's run records (engine/api/routes/chat/runs.py) beyond the run list and page
(chat.RunList / RunView): the trace mode, imported task states, reproductions and the votes on a turn's kind.
The run, bundle and task-state downloads are files.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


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


class EnvironmentRecordView(Contract):
    """PC-8.11: the environment of a green check and whether it is still this computer's
    (routes/chat/environment_records.py); reasons = why it is not ([] = it can be run again)."""

    record: dict[str, Any]
    summary: str
    available: bool
    reasons: list[str]


class EnvironmentRerun(Contract):
    """PC-8.11: the recorded commands run again in the same environment."""

    record_id: str
    ok: bool
    results: list[dict[str, Any]]   # {command, exit_code, ok, passed, failed, errors, output}
    same_files: bool                # the project files are the ones the record's checks ran on
    seconds: Number
    environment: str
