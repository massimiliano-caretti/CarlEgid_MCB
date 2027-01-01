"""
CarlEgid's own voice setting and the behaviour profile of a turn.

There is one voice setting, the default one ("assistant"): the reading voice chosen by the user, at its natural speed
and pitch, and the colour of the animated sphere of the companion window (interface/js/components/companion_avatar.js).
Earlier versions had more of them and let a user create others: a chat, a request or a file that still names one is
read as before and gets the default. data/personas.json, where they were saved, is never read nor changed, except to
take a deleted account's entries out of it.

In voice conversation mode the engine adds the rules of the spoken style (short sentences, no Markdown).
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from engine.core.i18n import mark
from engine.assistant.style.behavior_profiles import BehaviorProfile, BehaviorProfileStore
from engine.assistant.style.output_styles import OutputStyleStore, style_directives

logger = logging.getLogger(__name__)

DEFAULT_PERSONA_ID = "assistant"
SAVED_VOICE_PREFIX = "saved:"

# Added to the system prompt when the user talks by voice: the answer is read aloud sentence by sentence
SPOKEN_STYLE_DIRECTIVES = (
    "The user is talking to you by voice and your answer is read aloud as it is written. Speak naturally: "
    "short sentences, no Markdown, no headings, no bullet lists, no tables, no emoji, no URLs. "
    "Give the essential answer first; offer details only if asked. If code or a long document is really needed, "
    "say briefly that you put it in the chat."
)


@dataclass(frozen=True)
class Persona:
    id: str
    label: str
    description: str = ""
    directives: str = ""
    profile: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    voice: str = ""                         # "" = the user's reading voice
    speed: float = 1.0                      # speaking rate (1 = normal)
    pitch: float = 1.0                      # voice pitch (1 = natural)
    expressiveness: float = 0.5             # emphasis of the saved voices (Chatterbox exaggeration)
    avatar: dict[str, str] = field(default_factory=lambda: {"character": "orb", "color": "#10a37f"})
    emoji: str = ""
    builtin: bool = True
    owner: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# The label and the description are translated by the interface
DEFAULT_PERSONA = Persona(DEFAULT_PERSONA_ID, mark("Assistant"), mark("The usual {assistant}, with a friendly face"),
                          emoji="🙂")


class PersonaStore:
    """The one voice setting, and the earlier versions' file for an account's deletion (see the module docstring)."""

    def __init__(self, file_path: Path):
        self._file = file_path
        self._lock = threading.Lock()

    def list(self, user_id: str | None = None) -> list[Persona]:
        return [DEFAULT_PERSONA]

    def get(self, persona_id: str | None, user_id: str | None = None) -> Persona | None:
        """The default one by its id, otherwise None (an earlier version's id too)."""
        return DEFAULT_PERSONA if persona_id == DEFAULT_PERSONA_ID else None

    def delete_user(self, user_id: str) -> int:
        """A deleted account's entries taken out of the earlier versions' file; how many."""
        with self._lock:
            try:
                saved = json.loads(self._file.read_text(encoding="utf-8")) if self._file.exists() else []
            except (OSError, ValueError) as exc:
                logger.warning("%s not read: %s", self._file, exc)
                return 0
            if not isinstance(saved, list):
                return 0
            kept = [entry for entry in saved if not (isinstance(entry, dict) and entry.get("owner") == user_id)]
            if len(kept) < len(saved):
                from engine.core.atomic_write import atomic_write

                atomic_write(self._file, json.dumps(kept, ensure_ascii=False, indent=2))       # never half-written
            return len(saved) - len(kept)


# --------------------------------------------------------------------------- #
# Use in a chat turn
# --------------------------------------------------------------------------- #

def effective_profile(profiles: BehaviorProfileStore, profile_id: str | None, user_id: str | None,
                      voice_mode: bool = False, styles: OutputStyleStore | None = None, style_id: str | None = None,
                      default_style_id: str | None = None) -> BehaviorProfile:
    """
    The behaviour profile of the turn: the chat's, then the directives of the output style of the turn
    (engine/assistant/style/output_styles.py), then the spoken style in voice mode. With the default style and no voice
    the chat's profile is returned unchanged.
    default_style_id: the style of a turn that chose none (the conversation turns' default, output_styles.py
    conversation_default_style); it gives way to a profile with its own directives and to voice mode.
    """
    base = profiles.get(profile_id)
    directives = [base.directives] if base.directives else []
    if style_id is None and default_style_id and not voice_mode and not base.directives:
        style_id = default_style_id
    style = style_directives(styles, style_id, user_id)
    if style:
        directives.append(style)
    if voice_mode:
        directives.append(SPOKEN_STYLE_DIRECTIVES)
    if len(directives) == bool(base.directives):
        return base
    return replace(base, directives="\n\n".join(directives), options=dict(base.options))


def voice_settings() -> dict[str, Any]:
    """What the speech synthesis needs (the default voice setting's values)."""
    return {"voice": DEFAULT_PERSONA.voice, "speed": DEFAULT_PERSONA.speed, "pitch": DEFAULT_PERSONA.pitch,
            "expressiveness": DEFAULT_PERSONA.expressiveness}
