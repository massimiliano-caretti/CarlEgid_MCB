"""Answers of the live checks' routes (engine/api/routes/system/live_checks.py): the fields the page reads."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class LiveCheckAnswer(Contract):
    """One answer as stored: state works | fails | skip ("" = cleared), the note, when and on which version."""

    id: str
    state: str
    note: str | None = None
    at: str | None = None
    version: str | None = None


class LiveChecksView(Contract):
    """GET /api/live-checks: config/live_checks.yaml, the owner's answers and which needs are missing right now."""

    version: str                               # CarlEgid's version now
    areas: list[dict[str, Any]]
    needs: dict[str, dict[str, Any]]           # name -> {label, detect, available (true | false | null), reason}
    items: list[dict[str, Any]]
    answers: dict[str, dict[str, Any]]         # item id -> {state, note, at, version}
