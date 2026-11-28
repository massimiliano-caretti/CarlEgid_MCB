"""
Output styles: HOW the answers are written (explanatory, learning, structured...), chosen next to the behaviour
profile.

A behaviour profile says who the assistant is and how it samples; a persona adds a character and a voice; an output
style only shapes the form of the answer. All three end up in the same place: effective_profile
(engine/assistant/style/personas.py) appends the style's directives to the profile of the turn, after the persona's, so the
style rides on the existing profile mechanism (same part of the system prompt, same prompt-cache behaviour: it is
part of the stable prompt of the whole turn).

The "default" style has no directives: with it (or with no style, or with an unknown one) the profile of the turn is
returned unchanged and the prompt is byte-identical to the one sent before output styles existed.

A setting (agent.default_output_style_conversation, "conversational" by default) gives the conversation turns that
chose no style a default one (conversation_default_style below); coding turns, an explicit style, a persona or a
profile with its own directives never get it.

Built-in styles are fixed; custom ones are saved in data/output_styles.json and belong to the user who created them
(the same ownership rule as the personas: another user's style is invisible and ignored in a turn).
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from engine.core.i18n import mark, msg
from engine.assistant.style.behavior_profiles import keep_unreadable

DEFAULT_STYLE_ID = "default"
MAX_STYLES_PER_USER = 50
MAX_DIRECTIVES_CHARS = 4000


@dataclass
class OutputStyle:
    id: str
    label: str
    description: str = ""
    directives: str = ""                    # how to write the answer (text for the model, always English)
    builtin: bool = False
    owner: str | None = None                # user who created it (None = guest / single-user mode)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Labels and descriptions are translated by the interface; the directives are text for the model (always English)
BUILTIN_STYLES = [
    OutputStyle(DEFAULT_STYLE_ID, mark("Default"), mark("The usual answers of {assistant}"), "", builtin=True),
    OutputStyle(
        "explanatory", mark("Explanatory"), mark("Explains the choices it makes while it works"),
        "While you complete the task, add short \"Insight\" notes that explain the choices you make and the patterns "
        "of the code or of the subject (why this approach, what the alternatives were). Keep each note to two or "
        "three sentences and put it right after the step it explains; the task itself comes first.",
        builtin=True),
    OutputStyle(
        "learning", mark("Learning"), mark("Teaches by doing: leaves small parts for you to write"),
        "The user wants to learn by doing. Explain the reasoning step by step and, for small meaningful pieces "
        "(a function body, a formula, a decision), leave a clearly marked TODO for the user to complete, with a "
        "hint of what is needed. Never leave a TODO in something the user needs working right away; ask before "
        "doing a large piece that the user could write.",
        builtin=True),
    OutputStyle(
        "structured", mark("Structured"), mark("Headings, short bullet points and a summary first"),
        "Format the answer for quick reading: a one or two sentence summary first, then short sections with "
        "headings and bullet points; tables for comparisons. Avoid long paragraphs.",
        builtin=True),
    OutputStyle(
        "conversational", mark("Conversational"), mark("Natural prose, like a person talking; few tables and lists"),
        "Write in natural prose paragraphs, like a knowledgeable person talking. Use a table only to compare several "
        "items over several attributes, and a list only for real sequences of steps. No headings in short answers. "
        "Be concise.",
        builtin=True),
]


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40] or "style"


class OutputStyleStore:
    def __init__(self, file_path: Path):
        self._file = file_path
        self._lock = threading.Lock()
        self._styles: dict[str, OutputStyle] = {}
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
                keep_unreadable(self._file, exc)      # the next save would drop the user's styles: kept aside first
                stored = []
        self._styles = {s.id: s for s in BUILTIN_STYLES}
        for raw in stored if isinstance(stored, list) else []:
            if isinstance(raw, dict) and isinstance(raw.get("id"), str) and raw.get("id") and isinstance(raw.get("label"), str) \
                    and not raw.get("builtin") and raw["id"] not in self._styles:
                fields = {k: raw[k] for k in OutputStyle.__dataclass_fields__ if k in raw}
                self._styles[raw["id"]] = OutputStyle(**fields)

    def _save(self) -> None:
        from engine.core.atomic_write import atomic_write

        self._file.parent.mkdir(parents=True, exist_ok=True)
        custom = [s.to_dict() for s in self._styles.values() if not s.builtin]
        atomic_write(self._file, json.dumps(custom, ensure_ascii=False, indent=2))

    # ------------------------------------------------------------------ #
    # API
    # ------------------------------------------------------------------ #

    def list(self, user_id: str | None) -> list[OutputStyle]:
        """Built-in styles and the ones created by this user."""
        return [s for s in self._styles.values() if s.builtin or s.owner == user_id]

    def get(self, style_id: str | None, user_id: str | None) -> OutputStyle | None:
        """The style with that id if this user may use it, otherwise None."""
        style = self._styles.get(style_id or "")
        if style and (style.builtin or style.owner == user_id):
            return style
        return None

    def upsert(self, data: dict[str, Any], user_id: str | None) -> OutputStyle:
        label = str(data.get("label") or "").strip()[:60]
        if not label:
            raise ValueError(msg("A name is needed"))
        directives = str(data.get("directives") or "").strip()[:MAX_DIRECTIVES_CHARS]
        if not directives:
            raise ValueError(msg("Write how the answers should be written"))
        with self._lock:
            style_id = str(data.get("id") or "").strip()
            existing = self._styles.get(style_id) if style_id else None
            if existing and existing.builtin:
                raise ValueError(msg("Built-in output styles cannot be changed: create a new one"))
            if existing and existing.owner != user_id:
                raise ValueError(msg("Output style not found"))
            if not existing:
                if sum(1 for s in self._styles.values() if not s.builtin and s.owner == user_id) >= MAX_STYLES_PER_USER:
                    raise ValueError(msg("Too many output styles: delete one first"))
                base = slugify(label)
                style_id, number = base, 2
                while style_id in self._styles:
                    style_id, number = f"{base}-{number}", number + 1
            style = OutputStyle(id=style_id, label=label, description=str(data.get("description") or "").strip()[:200],
                                directives=directives, builtin=False, owner=user_id)
            self._styles[style_id] = style
            self._save()
        return style

    def delete(self, style_id: str, user_id: str | None) -> bool:
        with self._lock:
            style = self._styles.get(style_id)
            if not style or style.builtin or style.owner != user_id:
                return False
            del self._styles[style_id]
            self._save()
        return True

    def delete_user(self, user_id: str) -> int:
        """Removes the output styles of a deleted account."""
        with self._lock:
            doomed = [s.id for s in self._styles.values() if not s.builtin and s.owner == user_id]
            for style_id in doomed:
                del self._styles[style_id]
            if doomed:
                self._save()
        return len(doomed)


def style_directives(styles: OutputStyleStore | None, style_id: str | None, user_id: str | None) -> str:
    """The text added to the profile of the turn for this style ("" = default, unknown or another user's style)."""
    style = styles.get(style_id, user_id) if styles and style_id and style_id != DEFAULT_STYLE_ID else None
    if not style or not style.directives:
        return ""
    return f"Output style \"{style.label}\": {style.directives}"


def conversation_default_style(setting: str | None, conversation: bool) -> str | None:
    """
    The style a turn that chose none gets: on a conversation turn (never a coding one) the default of the conversation
    turns, agent.default_output_style_conversation. It depends only on the setting and on the kind of the turn, so
    every conversation turn of a chat gets the same style (stable prompt). None = no default ("" / "default"), as
    before. An explicit style, a persona or a profile with its own directives win (effective_profile, personas.py).
    """
    setting = (setting or "").strip() if conversation else ""
    return setting if setting and setting != DEFAULT_STYLE_ID else None
