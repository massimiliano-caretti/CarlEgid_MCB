"""Response contracts of the pronunciation dictionary of the voice (engine/api/routes/devices/pronunciation.py)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class PronunciationDictionary(Contract):
    """The shared entries (the owner edits them) and the reader's own (engine/assistant/speech/pronunciation.py)."""

    everyone: list[dict[str, Any]]
    mine: list[dict[str, Any]]
    owner: bool                        # true: the shared entries can be edited, regular expressions allowed
    limits: dict[str, int]


class PronunciationPreview(Contract):
    spoken: str                        # the audio text as a voice without phonemes reads it
