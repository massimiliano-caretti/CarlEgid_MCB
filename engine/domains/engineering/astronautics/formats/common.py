"""The size limit and the FormatError shared by the astronautics file formats."""

from __future__ import annotations

from engine.domains.engineering.astronautics import AstronauticsError

MAX_BYTES = 64 * 1024 * 1024


class FormatError(AstronauticsError):
    pass
