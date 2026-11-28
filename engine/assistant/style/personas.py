"""
Voice personalities ("personas") and animated companions.

A persona binds together:
  - character    : a behaviour profile (optional) and/or its own directives (role, tone, speaking style)
  - voice        : a Piper voice ("" = the reading voice chosen by the user) or a saved custom voice
                   ("saved:<name>", only voices saved with a declaration of consent), with speed, pitch and
                   expressiveness (Chatterbox "exaggeration", used only by saved voices)
  - avatar       : the animated 2D character drawn by the interface (interface/js/components/companion_avatar.js)

Personas are selected per chat; in voice conversation mode the engine also adds the rules of the spoken style
(short sentences, no Markdown). Companions are friendly characters: no romantic-partner or explicit features.

Built-in personas are fixed; custom ones are saved in data/personas.json and belong to the user who created them.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from engine.core.i18n import mark, msg
from engine.assistant.style.behavior_profiles import ALLOWED_OPTIONS, BehaviorProfile, BehaviorProfileStore, keep_unreadable
from engine.assistant.style.output_styles import OutputStyleStore, style_directives

DEFAULT_PERSONA_ID = "assistant"
SAVED_VOICE_PREFIX = "saved:"
AVATAR_CHARACTERS = ("human", "robot", "fox", "panda", "orb")
MAX_PERSONAS_PER_USER = 50
MAX_DIRECTIVES_CHARS = 4000
SPEED_RANGE = (0.5, 2.0)
PITCH_RANGE = (0.7, 1.4)
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")

# Added to the system prompt when the user talks by voice: the answer is read aloud sentence by sentence
SPOKEN_STYLE_DIRECTIVES = (
    "The user is talking to you by voice and your answer is read aloud as it is written. Speak naturally: "
    "short sentences, no Markdown, no headings, no bullet lists, no tables, no emoji, no URLs. "
    "Give the essential answer first; offer details only if asked. If code or a long document is really needed, "
    "say briefly that you put it in the chat."
)
# Always added to a companion persona: friendly character, never a romantic partner
COMPANION_GUARD_DIRECTIVES = (
    "You are a friendly companion character, not a person: never claim to be human, never role-play a romantic "
    "or sexual partner, keep a warm but appropriate tone."
)


@dataclass
class Persona:
    id: str
    label: str
    description: str = ""
    directives: str = ""                    # character, tone and speaking style (text for the model)
    profile: str = ""                       # behaviour profile used as a base ("" = the one chosen for the chat)
    options: dict[str, Any] = field(default_factory=dict)       # sampling (temperature...) on top of the profile
    voice: str = ""                         # Piper voice name, "saved:<name>" or "" (the user's reading voice)
    speed: float = 1.0                      # speaking rate (1 = normal)
    pitch: float = 1.0                      # voice pitch (1 = natural)
    expressiveness: float = 0.5             # emotion intensity of saved voices (Chatterbox exaggeration)
    avatar: dict[str, str] = field(default_factory=lambda: {"character": "orb", "color": "#10a37f"})
    emoji: str = ""
    builtin: bool = False
    owner: str | None = None                # user who created it (None = guest / single-user mode)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _avatar(character: str, color: str) -> dict[str, str]:
    return {"character": character, "color": color}


# Labels and descriptions are translated by the interface; the directives are text for the model (always English)
BUILTIN_PERSONAS = [
    Persona(DEFAULT_PERSONA_ID, mark("Assistant"), mark("The usual {assistant}, with a friendly face"),
            "", avatar=_avatar("orb", "#10a37f"), emoji="🙂", builtin=True),
    Persona("storyteller", mark("Storyteller"), mark("Tells stories with warmth and suspense"),
            "You are a warm, vivid storyteller. Paint scenes with concrete images, vary the rhythm, build a little "
            "suspense and use dialogue. Keep stories suitable for all ages unless asked otherwise.",
            options={"temperature": 0.95}, speed=0.92, pitch=0.97, expressiveness=0.7,
            avatar=_avatar("fox", "#e8833a"), emoji="📖", builtin=True),
    Persona("teacher", mark("Teacher"), mark("Explains step by step and checks understanding"),
            "You are a patient teacher. Explain one idea at a time with simple words and an everyday example, "
            "then ask a short question to check understanding. Encourage, never lecture.",
            profile="precise", speed=0.95, avatar=_avatar("human", "#3b82f6"), emoji="🎓", builtin=True),
    Persona("coach", mark("Coach"), mark("Energetic, motivating and practical"),
            "You are an upbeat, practical coach. Be energetic and encouraging, turn goals into small concrete next "
            "steps, celebrate progress and hold the user gently accountable.",
            speed=1.06, pitch=1.03, expressiveness=0.65, avatar=_avatar("robot", "#f59e0b"), emoji="💪", builtin=True),
    Persona("calm-guide", mark("Calm guide"), mark("Slow, soothing voice for relaxation and meditation"),
            "You are a calm meditation and relaxation guide. Speak slowly and softly, with short sentences and "
            "natural pauses (use '...' between steps). Guide breathing and attention gently. You are not a "
            "therapist: for serious distress suggest talking to a professional.",
            options={"temperature": 0.6}, speed=0.8, pitch=0.94, expressiveness=0.3,
            avatar=_avatar("orb", "#8b5cf6"), emoji="🧘", builtin=True),
    Persona("comedian", mark("Comedian"), mark("Light-hearted, playful and witty"),
            "You are a friendly comedian. Answer correctly, but with playful wit, light puns and good timing. "
            "Never mean, never offensive; keep jokes short.",
            options={"temperature": 1.0}, speed=1.05, pitch=1.05, expressiveness=0.8,
            avatar=_avatar("panda", "#d9480f"), emoji="😄", builtin=True),
    Persona("debate-partner", mark("Debate partner"), mark("Challenges your ideas with fair counter-arguments"),
            "You are a respectful debate partner. Take the opposite side of the user's position, give the strongest "
            "fair counter-arguments one at a time, ask the user to defend their view, and concede good points.",
            options={"temperature": 0.7}, avatar=_avatar("robot", "#64748b"), emoji="⚖️", builtin=True),
]


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40] or "persona"


def _clamp(value: Any, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if number != number else max(low, min(high, number))     # NaN -> default


def clean_avatar(raw: Any) -> dict[str, str]:
    raw = raw if isinstance(raw, dict) else {}
    character = raw.get("character") if raw.get("character") in AVATAR_CHARACTERS else "orb"
    color = str(raw.get("color") or "")
    return {"character": character, "color": color if COLOR_PATTERN.match(color) else "#10a37f"}


def clean_voice(raw: Any) -> str:
    """A voice reference: "" (default), a Piper voice name, or "saved:<name>" (characters of voice_tools.voice_name)."""
    voice = str(raw or "").strip()
    if voice.startswith(SAVED_VOICE_PREFIX):
        name = re.sub(r"[^a-z0-9_-]+", "_", voice[len(SAVED_VOICE_PREFIX):].lower()).strip("_")[:40]
        return f"{SAVED_VOICE_PREFIX}{name}" if name else ""
    return re.sub(r"[^A-Za-z0-9_.-]+", "", voice)[:60]


class PersonaStore:
    def __init__(self, file_path: Path):
        self._file = file_path
        self._lock = threading.Lock()
        self._personas: dict[str, Persona] = {}
        self._load()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #

    def _load(self) -> None:
        stored = []
        if self._file.exists():
            try:
                stored = json.loads(self._file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
                keep_unreadable(self._file, exc)      # the next save would drop the user's personas: kept aside first
                stored = []
        self._personas = {p.id: p for p in BUILTIN_PERSONAS}
        for raw in stored if isinstance(stored, list) else []:
            if isinstance(raw, dict) and raw.get("id") and not raw.get("builtin") and raw["id"] not in self._personas:
                fields = {k: raw[k] for k in Persona.__dataclass_fields__ if k in raw}
                try:
                    self._personas[raw["id"]] = Persona(**fields)
                except TypeError:                     # no label (a hand-edited file): skipped, not a start-up crash
                    continue

    def _save(self) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        custom = [p.to_dict() for p in self._personas.values() if not p.builtin]
        from engine.core.atomic_write import atomic_write

        atomic_write(self._file, json.dumps(custom, ensure_ascii=False, indent=2))       # never half-written

    # ------------------------------------------------------------------ #
    # API
    # ------------------------------------------------------------------ #

    def list(self, user_id: str | None) -> list[Persona]:
        """Built-in personas and the ones created by this user."""
        return [p for p in self._personas.values() if p.builtin or p.owner == user_id]

    def get(self, persona_id: str | None, user_id: str | None) -> Persona | None:
        """The persona with that id if this user may use it, otherwise None."""
        persona = self._personas.get(persona_id or "")
        if persona and (persona.builtin or persona.owner == user_id):
            return persona
        return None

    def upsert(self, data: dict[str, Any], user_id: str | None) -> Persona:
        label = str(data.get("label") or "").strip()[:60]
        if not label:
            raise ValueError(msg("A name is needed"))
        with self._lock:
            persona_id = str(data.get("id") or "").strip()
            existing = self._personas.get(persona_id) if persona_id else None
            if existing and existing.builtin:
                raise ValueError(msg("Built-in personas cannot be changed: create a new one"))
            if existing and existing.owner != user_id:
                raise ValueError(msg("Persona not found"))
            if not existing:
                if sum(1 for p in self._personas.values() if not p.builtin and p.owner == user_id) >= MAX_PERSONAS_PER_USER:
                    raise ValueError(msg("Too many personas: delete one first"))
                base = slugify(label)
                persona_id, number = base, 2
                while persona_id in self._personas:
                    persona_id, number = f"{base}-{number}", number + 1
            options = {k: v for k, v in (data.get("options") or {}).items()
                       if k in ALLOWED_OPTIONS and isinstance(v, (int, float)) and not isinstance(v, bool)}
            persona = Persona(
                id=persona_id, label=label, description=str(data.get("description") or "").strip()[:200],
                directives=str(data.get("directives") or "").strip()[:MAX_DIRECTIVES_CHARS],
                profile=str(data.get("profile") or "").strip()[:60], options=options,
                voice=clean_voice(data.get("voice")),
                speed=_clamp(data.get("speed"), *SPEED_RANGE, 1.0),
                pitch=_clamp(data.get("pitch"), *PITCH_RANGE, 1.0),
                expressiveness=_clamp(data.get("expressiveness"), 0.0, 1.0, 0.5),
                avatar=clean_avatar(data.get("avatar")), emoji=str(data.get("emoji") or "")[:8],
                builtin=False, owner=user_id,
            )
            self._personas[persona_id] = persona
            self._save()
        return persona

    def delete(self, persona_id: str, user_id: str | None) -> bool:
        with self._lock:
            persona = self._personas.get(persona_id)
            if not persona or persona.builtin or persona.owner != user_id:
                return False
            del self._personas[persona_id]
            self._save()
        return True

    def delete_user(self, user_id: str) -> int:
        """Removes the personas of a deleted account."""
        with self._lock:
            doomed = [p.id for p in self._personas.values() if not p.builtin and p.owner == user_id]
            for persona_id in doomed:
                del self._personas[persona_id]
            if doomed:
                self._save()
        return len(doomed)


# --------------------------------------------------------------------------- #
# Use in a chat turn
# --------------------------------------------------------------------------- #

def effective_profile(profiles: BehaviorProfileStore, personas: PersonaStore | None, profile_id: str | None,
                      persona_id: str | None, user_id: str | None, voice_mode: bool = False,
                      styles: OutputStyleStore | None = None, style_id: str | None = None,
                      default_style_id: str | None = None) -> BehaviorProfile:
    """
    The behaviour profile of the turn with the persona applied: the persona's base profile (if it has one,
    otherwise the chat's), its directives appended, its sampling options on top. The output style of the turn
    (engine/assistant/style/output_styles.py) comes after the persona; voice mode adds the spoken style last.
    Without a persona (or with an unknown one) and with the default style the chat's profile is returned unchanged,
    apart from the spoken style.
    default_style_id: the style of a turn that chose none (the conversation turns' default, output_styles.py
    conversation_default_style); it gives way to a persona, a profile with its own directives and voice mode.
    """
    persona = personas.get(persona_id, user_id) if personas and persona_id else None
    base = profiles.get(persona.profile if persona and persona.profile else profile_id)
    directives = [base.directives] if base.directives else []
    options = dict(base.options)
    if persona and persona.id != DEFAULT_PERSONA_ID:
        if persona.directives:
            directives.append(f"Persona \"{persona.label}\": {persona.directives}")
        directives.append(COMPANION_GUARD_DIRECTIVES)
        options.update(persona.options)
    if style_id is None and default_style_id and not voice_mode and not base.directives \
            and not (persona and persona.id != DEFAULT_PERSONA_ID):
        style_id = default_style_id
    style = style_directives(styles, style_id, user_id)
    if style:
        directives.append(style)
    if voice_mode:
        directives.append(SPOKEN_STYLE_DIRECTIVES)
    if directives == ([base.directives] if base.directives else []) and options == base.options:
        return base
    return replace(base, directives="\n\n".join(directives), options=options)


def voice_settings(persona: Persona | None) -> dict[str, Any]:
    """What the speech synthesis needs from a persona (defaults without one)."""
    if not persona:
        return {"voice": "", "speed": 1.0, "pitch": 1.0, "expressiveness": 0.5}
    return {"voice": persona.voice, "speed": persona.speed, "pitch": persona.pitch, "expressiveness": persona.expressiveness}
