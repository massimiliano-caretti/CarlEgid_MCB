"""
Response contracts of the media helpers (engine/api/routes/files/): diagram drawings, the table view, painted image
edits, the player's commands and the video jobs. Files themselves (model.glb, midi.wav, slices) stay untyped.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract
from engine.api.contracts.conversations import Message


class DiagramDrawing(Contract):
    svg: str
    summary: str
    warnings: list[str]


class TablePage(Contract):
    """One page of a tabular file (engine/formats/tabular.py query_table)."""

    columns: list[str]
    rows: list[list[Any]]
    total: int                             # rows after the search
    all_rows: int
    offset: int
    truncated: bool


class PaintedEdit(Contract):
    message: Message                       # the answer carrying the edited image
    files: list[dict[str, Any]]


class MediaCommand(Contract):
    command: dict[str, Any] | None         # {action, value}; null: not a player command


class VideoJob(Contract):
    """A video extension / soundtrack job running in the background (routes/files/videos.py)."""

    id: str
    kind: str                              # extend | audio
    conversation_id: str
    state: str                             # running | done | failed | cancelled
    status: str
    error: str | None
    message: dict[str, Any] | None         # the answer once done
