"""
The model's knowledge cutoff read from its own metadata (Ollama /api/show), for the knowledge-cutoff rule
(engine/coding/knowledge/cutoff.py).

The model registry already reads /api/show once per model when it lists the models; it hands the answer to
note_model_metadata, which keeps per model name (no extra call, offline, deterministic):
  - a stated cutoff: the first of system prompt, template, Modelfile, license and the string model_info values that
    says it ("Cutting Knowledge Date: December 2023" of the Llama 3.x templates, "knowledge cutoff: 2024-06",
    "training data up to October 2023");
  - an upper bound: the model file's date (modified_at, general.date): a model cannot know what came after it.
cutoff.model_cutoff (coding) uses them under the settings: a model prefix in agent.model_knowledge_cutoffs wins,
then the stated cutoff, then "default" lowered to the upper bound.
"""

from __future__ import annotations

import re
import threading
from datetime import date

MONTHS = {name: index for index, names in enumerate(
    (("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
     ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"), ("november", "nov"),
     ("december", "dec")), start=1) for name in names}
MONTH = r"(?P<month>" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?,?\s+(?P<year>(?:19|20)\d\d)"
ISO = r"(?P<iso_year>(?:19|20)\d\d)[-/.](?P<iso_month>0?[1-9]|1[0-2])\b"
LEAD = (r"(?:cutting\s+knowledge\s+date|knowledge\s+cut-?\s*off(?:\s+date)?|training\s+(?:data\s+)?cut-?\s*off"
        r"|(?:trained\s+on|training)\s+data\s+(?:up\s+to|until|through|as\s+of))")
STATED = re.compile(LEAD + r"\s*(?:is|was|of|:|-|=)?\s*(?:in\s+|around\s+)?(?:" + MONTH + "|" + ISO + ")", re.IGNORECASE)
SOURCES = ("system", "template", "modelfile", "license")
MAX_SCANNED = 200_000                           # characters per field
MAX_MODELS = 256

_lock = threading.Lock()
_known: dict[str, tuple[str, str, str]] = {}    # model name -> (stated "YYYY-MM", where it was read, upper "YYYY-MM")


def stated_cutoff(text: str) -> str:
    """"YYYY-MM" of the first stated knowledge cutoff in the text ("" when none)."""
    match = STATED.search(str(text or "")[:MAX_SCANNED])
    if not match:
        return ""
    if match.group("year"):
        return f"{int(match.group('year')):04d}-{MONTHS[match.group('month').lower()]:02d}"
    return f"{int(match.group('iso_year')):04d}-{int(match.group('iso_month')):02d}"


def _month_of(value) -> str:
    match = re.match(r"\s*((?:19|20)\d\d)-(\d\d)", str(value or ""))
    return f"{match.group(1)}-{match.group(2)}" if match else ""


def cutoff_from_show(shown: dict) -> tuple[str, str, str]:
    """(stated cutoff, its source field, upper bound) from an /api/show answer; "" for what it does not give."""
    shown = shown if isinstance(shown, dict) else {}
    info = shown.get("model_info") if isinstance(shown.get("model_info"), dict) else {}
    stated, source = "", ""
    fields = [(name, shown.get(name)) for name in SOURCES]
    fields += [(f"model_info.{key}", value) for key, value in sorted(info.items()) if isinstance(value, str)]
    for name, value in fields:
        stated = stated_cutoff(value) if isinstance(value, str) else ""
        if stated:
            source = name
            break
    bounds = [month for month in (_month_of(shown.get("modified_at")), _month_of(info.get("general.date"))) if month]
    return stated, source, min(bounds) if bounds else ""


def note_model_metadata(name: str, shown: dict) -> None:
    """Keeps what the /api/show answer of `name` says about its cutoff (called by the model registry)."""
    if not name:
        return
    found = cutoff_from_show(shown)
    with _lock:
        if not any(found):
            _known.pop(name, None)
            return
        if len(_known) >= MAX_MODELS and name not in _known:
            _known.pop(next(iter(_known)))
        _known[name] = found


def metadata_of(name: str) -> tuple[str, str, str]:
    """(stated, source, upper bound) kept for the model (the ":latest" tag optional); empty strings when unknown."""
    with _lock:
        for key in (name, f"{name}:latest", name.removesuffix(":latest")):
            if key in _known:
                return _known[key]
    return "", "", ""


def month_end(value: str) -> date | None:
    """First day after the "YYYY-MM" month (the end of the cutoff month), None for anything else."""
    match = re.match(r"(\d{4})-(\d{1,2})", str(value or ""))
    if not match or not 1 <= int(match.group(2)) <= 12:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    return date(year + (month == 12), (month % 12) + 1, 1)


def clear() -> None:
    with _lock:
        _known.clear()
