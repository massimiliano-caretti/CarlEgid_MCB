"""The editor review's errors and limits."""

from __future__ import annotations

import logging
import re
import threading



logger = logging.getLogger("engine.integrations.editor_review")

MAX_REVIEW_FILE_BYTES = 2_000_000        # larger files are listed without texts and hunks
MAX_NOTES = 30
NOTE_SNIPPET_LINES = 6
NOTE_LINE_CHARS = 160
MAX_COMMENT_CHARS = 600
LINE = re.compile(r"[^\n]*\n|[^\n]+$")
_lock = threading.RLock()


class ReviewError(Exception):
    """A review action that cannot be applied (status: HTTP status for the route)."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# Diagnostics and evidence feeds
# --------------------------------------------------------------------------- #

ERROR_LEVELS = {"error", "critical", "high", "blocker", "fatal", "e"}
WARNING_LEVELS = {"warning", "warn", "medium", "moderate", "w"}
HINT_LEVELS = {"hint", "note", "style", "convention"}
CARD_KINDS = ("verification", "delivery_report")
INTERJECTION_PREFIX = "[Message sent while you were working]"
