"""
The effort levels under Claude's names (the owner, 2026-11-28): the clients show Auto, Low, Medium, High and Max, and
every entry point (the chat request, the API header x-carlegid-effort, an agent file's `effort:`) accepts Claude's
names as well as CarlEgid's own:

  low     fast     quick model, no reasoning, no final checks
  medium  normal   CarlEgid picks model and depth for each request
  high    deep     strongest model, reasoning, more steps and verification
  xhigh   deep     Claude's "extra high": CarlEgid has no separate level between deep and heavy, so the nearest below
  max     heavy    as deep, then several independent answers compared by a judge

Kept light (no import): the API compatibility layer reads it.
"""

from __future__ import annotations

CLAUDE_NAMES = {"low": "fast", "medium": "normal", "high": "deep", "xhigh": "deep", "max": "heavy"}


def normalize_effort(value: object) -> str:
    """CarlEgid's name of an effort ("" for nothing); Claude's names are translated, anything else is returned
    lower-cased for the caller to accept or refuse as before."""
    text = str(value or "").strip().lower()
    return CLAUDE_NAMES.get(text, text)
