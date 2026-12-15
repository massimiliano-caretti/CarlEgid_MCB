"""Response contracts of the IDE plugins: /api/editor/... (engine/integrations/editor_review/, editor_completion.py)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class ContextSaved(Contract):
    ok: bool
    file: str


class CurrentContext(Contract):
    context: str | None                # the editor context as the prompt describes it, null when none is fresh


class EditorCapabilities(Contract):
    api: int                           # EDITOR_API_VERSION
    features: list[str]


class Prewarm(Contract):
    state: str                         # off | loaded | loading | skipped (engine/integrations/editor_prewarm.py)
    model: str                         # the model of the next turn ("" when off)
    reason: str                        # why it was skipped or is off; "" otherwise


class ChangeCheckpoint(Contract):
    id: int
    label: str | None
    created_at: str | None


class Changes(Contract):
    """The files changed by a turn with their hunks (editor_review.changes)."""

    checkpoint: ChangeCheckpoint | None
    points: list[Any]
    root: str | None
    files: list[dict[str, Any]]
    pending: int | None = None
    busy: bool


class Accepted(Contract):
    accepted: int
    noted: bool | None = None


class Rejected(Contract):
    """One file rejected (its entry after the change) or every change of the turn (the restored files)."""

    file: dict[str, Any] | None = None
    restored: list[Any] | None = None


class Diagnostics(Contract):
    message_id: str | None
    card_id: Any
    status: Any
    root: str | None
    diagnostics: list[dict[str, Any]]


class Evidence(Contract):
    run_id: str | None
    message_id: str | None
    root: str | None
    runs: list[Any]
    tests: list[dict[str, Any]]
    summary: dict[str, Any] | None


class Review(Contract):
    """"Review my diff" (one reviewer) or the review panel (target, reviewers, dismissed, security)."""

    ran: bool
    findings: list[dict[str, Any]]
    diagnostics: list[dict[str, Any]]
    summary: str
    model: str
    seconds: Number
    error: str
    repos: list[dict[str, Any]] | None = None     # one reviewed diff per repository (project + added folders)


class CompletionStatus(Contract):
    enabled: bool
    candidates: list[Any]


class Completion(Contract):
    completion: str
    model: str | None
    reason: Any
    cached: bool
    elapsed_ms: int


class NextEditChange(Contract):
    symbol: str                        # "parse", "Cart.total"
    line: int                          # line of the signature (1-based)
    description: str                   # "changed parse(text) -> parse(text, *, strict) (new required parameter...)"


class NextEditTarget(Contract):
    path: str                          # absolute path of the caller's file
    rel: str                           # the same, relative to the project folder
    line: int                          # 1-based
    text: str                          # the calling line (trimmed)
    certain: bool                      # resolved to the changed symbol and certainly incompatible
    symbol: str


class NextEdit(Contract):
    """Callers left behind by a signature change of the open file (engine/integrations/editor_next_edit.py)."""

    changes: list[NextEditChange]
    targets: list[NextEditTarget]
    baseline: str                      # editor | commit | disk | none: what the signature was compared with
    elapsed_ms: int
