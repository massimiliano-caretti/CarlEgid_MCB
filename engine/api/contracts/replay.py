"""
Response contracts of the replays and the regression suite (SG-4, engine/api/routes/chat/replay.py; formats in
docs/REPLAY.md). Only the fields the clients rely on are declared: the rest of a record passes through unchanged.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class ReplayRun(Contract):
    """One replay: running, done (with its comparison) or failed (with its errors)."""

    id: str
    status: str                  # running | done | failed
    conversation_id: str         # the replay's new chat
    source: dict[str, Any]       # {conversation_id, message_id, request, model} of the original turn
    options: dict[str, Any]      # {policy, allow_irreversible, judge}
    notes: list[str]             # earlier_messages | attachments_missing | options_unknown | project_files_current
    permissions: list[dict[str, Any]]   # {tool, decision, reason, irreversible} of every dialog of the replay
    errors: list[str]
    before: Any                  # the original turn's snapshot (engine/agents/replay/snapshot.py)
    after: Any                   # the replay's snapshot, null while it runs
    comparison: Any              # {verdict, cost, dimensions: [{dimension, verdict, before, after, by, evidence}]}


class ReplayCase(Contract):
    """A conquered case of the user's regression suite, as the lists show it."""

    id: str
    title: str
    expect: str                  # not_worse | same | better
    note: str
    model: Any
    conversation_id: Any         # the pinned turn's chat (it may be gone: the case keeps what it needs)
    message_id: Any


class ReplayCases(Contract):
    cases: list[ReplayCase]
    last: dict[str, Any]         # case id -> its latest result (passed, verified, regression, verdict, seconds...)


class ReplayCaseRemoved(Contract):
    removed: bool


class ReplaySuiteRun(Contract):
    """A run of the whole suite: its progress, then its report (verified correct solutions per hour, regressions)."""

    id: str
    status: str                  # running | done | stopped
    total: int
    done: int
    report: Any                  # null while it runs (engine/agents/replay/suite.py report)
