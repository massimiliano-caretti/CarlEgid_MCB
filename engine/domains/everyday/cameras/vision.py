"""
Analysis of camera images by the LOCAL vision model only.

Camera images are owner-only personal data: they go only to a vision model served by this computer's Ollama (a
model whose name marks it as an Ollama cloud model is refused), never to an online model or service. The question
asks for categories only — "a person", "a courier", "a car", "a cat" — and forbids recognising or naming people
(no face recognition, GDPR): the answer is checked again and identity words are dropped.

    analyse(services, images, focus)  -> Verdict(relevant, subjects, description, false_alarm, model)
        `relevant` is the false-alarm filter: shadows, leaves, rain, insects, light changes, passing cars on the
        street are NOT relevant (unless the focus asks for cars); a person, an animal, a vehicle stopping, a parcel
        are.
    clip frames: frame_times(duration) gives the seconds of the frames taken from a clip (start, middle, end).
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any
from engine.core.service_views import ModelAccess

MAX_IMAGES = 4
CLOUD_SUFFIXES = ("-cloud", ":cloud")
ALLOWED_SUBJECTS = ("person", "courier", "delivery", "parcel", "car", "vehicle", "truck", "bicycle", "motorbike",
                    "cat", "dog", "bird", "animal", "nothing")
FALSE_ALARMS = ("none", "shadow", "leaves", "rain", "snow", "insect", "light change", "passing car", "camera noise",
                "other")
# Words that would identify a person: never kept in a description (the prompt forbids them already)
IDENTITY = re.compile(r"\b(?:looks like|resembles|identified as|recogni[sz]ed as|is probably|named|whose name)\b[^.;]*",
                      re.IGNORECASE)
# A capitalised word as the subject of "is at the door" / "arrives" ("John is at the door", "Marco entra"): a name,
# replaced by "a person" unless it is an ordinary first word of a sentence (an article, a pronoun, a subject word)
NAMED_SUBJECT = re.compile(
    r"(?:(?<=^)|(?<=[.;,!?]\s)|(?<=\b[Tt]hen\s)|(?<=\band\s)|(?<=\b[Pp]oi\s)|(?<=\se\s))([A-Z\u00c0-\u00de][a-z\u00df-\u00ff']+)(?=\s+(?:is|was|are|walks|arrives|enters|leaves|"
    r"stands|comes|goes|rings|opens|picks|drops|è|sta|arriva|entra|esce|suona|apre|lascia|prende)\b)")
ORDINARY_STARTS = {"a", "an", "the", "one", "two", "someone", "somebody", "nobody", "no", "nothing", "it", "this",
                   "that", "there", "he", "she", "they", "un", "una", "uno", "il", "lo", "la", "le", "gli", "i",
                   "qualcuno", "nessuno", "niente", "lui", "lei", "questo", "questa", "c'è", "someone's", "everything",
                   "man", "woman", "child", "kid", "boy", "girl", "people", "persona", "uomo", "donna", "bambino",
                   "bambina", "corriere", "postino", "postman", "mailman", "visitor", "neighbour", "neighbor",
                   *ALLOWED_SUBJECTS, *(f"{s}s" for s in ALLOWED_SUBJECTS)}


def without_identity(text: str) -> str:
    """A description with no identity phrase and no name as the subject of a sentence."""
    text = IDENTITY.sub("", text)

    def replace(match: re.Match) -> str:
        if match.group(1).lower() in ORDINARY_STARTS:
            return match.group(1)
        head = match.string[:match.start()].rstrip()
        return "A person" if not head or head[-1] in ".;!?" else "a person"

    return NAMED_SUBJECT.sub(replace, text)

PROMPT = (
    "You check a frame (or frames) of a home security camera. {focus}"
    "NEVER recognise, identify or name a person and never describe faces: say only \"a person\", \"a courier\", "
    "\"a child\" and what they do. Decide whether this is a real event or a false alarm (shadows, moving leaves or "
    "branches, rain, snow, insects on the lens, a light change, a car just passing on the street, camera noise). "
    "Answer ONLY with JSON: {{\"relevant\": true|false, \"subjects\": [words from {subjects}], "
    "\"false_alarm\": one of {alarms}, \"description\": \"one short sentence\"}}."
)


class LocalVisionUnavailable(RuntimeError):
    pass


@dataclass
class Verdict:
    relevant: bool | None
    subjects: list[str] = field(default_factory=list)
    description: str = ""
    false_alarm: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"relevant": self.relevant, "subjects": self.subjects, "description": self.description,
                "false_alarm": self.false_alarm, "model": self.model}


def is_local_model(name: str) -> bool:
    return bool(name) and not str(name).lower().endswith(CLOUD_SUFFIXES)


async def local_vision_model(services: ModelAccess) -> str:
    """The vision model of this computer (the configured one first); LocalVisionUnavailable otherwise."""
    preferred = getattr(getattr(services.settings, "ollama", None), "vision_model", "") or None
    model = await services.models.first_with("vision", preferred=preferred)
    if model is None:
        raise LocalVisionUnavailable("no local vision model is installed in Ollama: the images cannot be analysed "
                                     "(CarlEgid never sends camera images to an online model)")
    if not is_local_model(model.name) or getattr(model, "source", "ollama") != "ollama":
        raise LocalVisionUnavailable(f"{model.name} is not a local model: camera images are analysed only locally")
    return model.name


def frame_times(duration: float) -> list[float]:
    """Seconds of the frames analysed for a clip (start, middle, end; one frame for a very short clip)."""
    if duration <= 1.5:
        return [0.0]
    return [0.5, round(duration / 2, 2), round(max(duration - 0.5, 0.0), 2)]


def parse_verdict(text: str, model: str = "") -> Verdict:
    """The model's JSON answer, checked (unknown subjects dropped, identity phrases removed)."""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict) or not data:
        cleaned = without_identity(" ".join(str(text or "").split()))[:300]
        return Verdict(None, [], cleaned.strip(), "", model)
    subjects = [str(s).strip().lower() for s in data.get("subjects") or [] if isinstance(s, str)]
    subjects = [s for s in dict.fromkeys(subjects) if s in ALLOWED_SUBJECTS and s != "nothing"]
    alarm = str(data.get("false_alarm") or "").strip().lower()
    relevant = data.get("relevant")
    relevant = relevant if isinstance(relevant, bool) else None
    description = without_identity(" ".join(str(data.get("description") or "").split()))[:300].strip()
    return Verdict(relevant, subjects, description, alarm if alarm in FALSE_ALARMS else "", model)


async def analyse(services: ModelAccess, images: list[bytes], focus: str = "") -> Verdict:
    """Asks the local vision model about the images (at most MAX_IMAGES)."""
    if not images:
        raise ValueError("no image to analyse")
    model = await local_vision_model(services)
    focus_text = f"The user wants to know: {' '.join(str(focus).split())[:300]}. " if focus else ""
    prompt = PROMPT.format(focus=focus_text, subjects=", ".join(ALLOWED_SUBJECTS), alarms=", ".join(FALSE_ALARMS))
    encoded = [base64.b64encode(data).decode("ascii") for data in images[:MAX_IMAGES]]
    reply = await services.ollama.chat(model, [{"role": "user", "content": prompt, "images": encoded}], think=False)
    return parse_verdict((reply or {}).get("content") or "", model)
