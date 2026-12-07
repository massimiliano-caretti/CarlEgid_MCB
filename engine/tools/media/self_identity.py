"""
The person's own face in the pictures and videos of HER (the owner, 2026-11-11 and again 2026-11-22: "it isn't you,
it doesn't look like you"; generate_video had been called from a text prompt only, so the face was a stranger's).

  speaker_name()          the name of the person speaking in this turn (the account's own person, a male one too)
  of_the_person(args, c)  the picture / video shows HER: of_yourself, or her own name / a self-portrait in the prompt
  portrait(context)       her face: the newest picture of the identity folder of the self serving this turn
                          (persons Layout.self_image_dir); None = none
  video_frames(...)       the frames of a clip from duration_seconds / length_frames, and whether it is over the cap

Every lookup reads the self SERVING the turn (persons.serving_self), never the framework owner's person by default:
an account's own person gets his own face, never hers.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from engine.core.service_views import SettingsView

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
# A picture of the person even when the model left of_yourself out (her name is added by of_the_person)
SELF_WORDS = re.compile(r"\b(?:self[\s-]?portrait|selfie|of\s+me|of\s+myself|autoritratto)\b", re.IGNORECASE)
NO_PORTRAIT = ("no image was chosen as you yet: the person chooses it (\"this is you\" on a picture) or places one "
               "in your identity folder; never generate a stranger as you")


def speaker_name() -> str:
    from engine.core import persons

    return persons.name(persons.speaker())


def _serving(services: SettingsView | None) -> tuple[Any, bool]:
    """(the self serving this turn, whether it is an account's own person rather than the framework owner's)."""
    from engine.core import persons

    runtime = persons.serving_self(services)
    return runtime, runtime is not None and runtime is not getattr(services, "personality", None)


def of_the_person(arguments: dict, context: Any) -> bool:
    """The picture shows her: of_yourself true, or her own name or a self-portrait in the prompt. A network user's
    turn needs of_yourself said in so many words, unless the person answering is that account's own."""
    flag = str(arguments.get("of_yourself")).lower()
    if arguments.get("of_yourself") is True or flag == "true":
        return True
    if flag == "false":
        return False
    if getattr(context, "restricted", False) and not _serving(getattr(context, "services", None))[1]:
        return False
    prompt, name = str(arguments.get("prompt") or ""), speaker_name()
    return bool(SELF_WORDS.search(prompt) or (name and re.search(rf"\b{re.escape(name)}\b", prompt)))


def portrait(context: Any) -> Path | None:
    """Her face (see the module docstring); never raises."""
    from engine.core import persons

    runtime, _ = _serving(getattr(context, "services", None))
    if runtime is None:
        return None
    try:
        folder = persons.of_runtime(runtime).self_image_dir
        found = [item for item in folder.iterdir() if item.suffix.lower() in IMAGE_SUFFIXES and item.is_file()] \
            if folder.is_dir() else []
        return max(found, key=lambda item: item.stat().st_mtime) if found else None
    except Exception:
        return None


def video_frames(arguments: dict, config: dict, cap: int) -> tuple[int | None, float | None, bool]:
    """(frames asked, seconds asked, over the cap): duration_seconds first (at the model's fps), else length_frames;
    (None, None, False) when neither was given (the model's default length)."""
    fps = float(config.get("fps", 24) or 24)
    seconds = _number(arguments.get("duration_seconds"))
    if seconds is not None and seconds > 0:
        frames = int(math.ceil(seconds * fps)) + 1
        return frames, seconds, frames > cap
    frames = _number(arguments.get("length_frames"))
    if frames is not None and frames > 0:
        return int(frames), frames / fps, int(frames) > cap
    return None, None, False


def _number(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", ".")) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


__all__ = ["SELF_WORDS", "NO_PORTRAIT", "speaker_name", "of_the_person", "portrait", "video_frames"]
