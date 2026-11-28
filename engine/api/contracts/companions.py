"""
Response contracts of how CarlEgid looks and speaks: the animated photograph (engine/api/routes/integrations/
avatar_photo.py; his companion window's feed, devices/companion_feed.py), the voice personas (personas.py) and the
output styles (output_styles.py).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class AvatarPhotoView(Contract):
    """GET /api/avatar-photo (engine/integrations/avatar_photo.py view): usable when enabled and reachable."""

    enabled: bool
    reachable: bool
    url: str
    embed_url: str
    mode: str                    # 2d | 3d
    has_3d: bool
    gaze: str                    # ahead | pointer | face
    webcams: list[dict[str, Any]]
    who: str = "person"          # whose face: person (her self on) | carlegid (off: avatar_faces.py)


class AvatarExpression(Contract):
    weights: dict[str, Number]   # {expression: weight} sent to the avatar ({} while it is off)
    sent: bool


class AvatarSent(Contract):
    sent: bool


class AvatarMode(Contract):
    mode: str
    ok: bool


class AvatarGaze(Contract):
    gaze: str
    ok: bool


class CompanionHeard(Contract):
    """POST /api/companion-feed/say (engine/integrations/companion_feed.py): how many companion windows listen."""

    listening: int


class CompanionAsked(Contract):
    """POST /api/companion-feed/ask (engine/integrations/companion_asks.py): an editor took the spoken request."""

    delivered: bool


class Persona(Contract):
    """A voice persona (engine/assistant/style/personas.py Persona.to_dict); the default one may carry its person."""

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


class PersonaVoices(Contract):
    builtin: list[Any]           # the installed Piper voices
    saved: list[dict[str, Any]]  # the user's voices saved with consent: {id, name}
    characters: list[str]


class OutputStyle(Contract):
    """An output style (engine/assistant/style/output_styles.py OutputStyle.to_dict)."""

    id: str
    label: str
    description: str
    directives: str
    builtin: bool
    owner: str | None
