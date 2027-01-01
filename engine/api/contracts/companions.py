"""
Response contracts of how CarlEgid looks and speaks: the companion window's feed (engine/api/routes/
devices/companion_feed.py), CarlEgid's voice setting (personas.py) and the
output styles (output_styles.py).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class CompanionHeard(Contract):
    """POST /api/companion-feed/say (engine/integrations/companion_feed.py): how many companion windows listen."""

    listening: int


class CompanionAsked(Contract):
    """POST /api/companion-feed/ask (engine/integrations/companion_asks.py): an editor took the spoken request."""

    delivered: bool


class Persona(Contract):
    """A voice setting (engine/assistant/style/personas.py, to_dict): a voice and style preset."""

    id: str
    label: str
    description: str
    directives: str
    profile: str
    options: dict[str, Any]
    voice: str
    avatar: dict[str, Any]
    emoji: str
    builtin: bool
    owner: str | None


class OutputStyle(Contract):
    """An output style (engine/assistant/style/output_styles.py OutputStyle.to_dict)."""

    id: str
    label: str
    description: str
    directives: str
    builtin: bool
    owner: str | None
