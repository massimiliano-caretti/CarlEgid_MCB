"""
The grammatical gender CarlEgid uses about itself, as once chosen in the interface (the owner's request of 2026-10-23).
The interface's question and its /api/assistant/gender routes were deleted on 2026-12-15 (UI-26: the Entity, no
persons); a choice already saved is still honoured, so an installed copy answers as before.

A saved choice is <data_dir>/assistant_identity.json, laid over the configuration at start: agent.assistant_gender
takes it, and every reader (assistant_identity.gender_line, gender_agreement) works unchanged. Without the file the
configuration decides (agent.assistant_gender, neutral by default: the prompts byte-identical).

  feminine   one line: CarlEgid speaks of itself in the feminine; the Italian agreement fix (agent.gender_agreement_fix)
             is switched on with it
  masculine  one line: in the masculine
  machine    one line: as a machine, without a grammatical gender ("ho finito", "il sistema è pronto")
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from engine.core import persons

logger = logging.getLogger(__name__)

FILE_NAME = "assistant_identity.json"
CHOICES = ("feminine", "masculine", "machine")


def settings_file(data_dir: Path) -> Path:
    """<data>/assistant_identity.json (with storage.legacy_persons on: the reference profile's own file, as before)."""
    if persons.legacy():
        return persons.layout(Path(data_dir), persons.MAIN).gender_file
    return Path(data_dir) / FILE_NAME


def apply(agent: Any, gender: str) -> None:
    agent.assistant_gender = gender
    if gender == "feminine":
        agent.gender_agreement_fix = True                 # its Italian self-references kept feminine


def chosen(data_dir: Path) -> str:
    """The saved choice ("" when none, or the file is not valid)."""
    path = settings_file(data_dir)
    try:
        value = str(json.loads(path.read_text(encoding="utf-8")).get("gender") or "") if path.exists() else ""
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("Ignoring %s: %s", path, exc)
        return ""
    return value if value in CHOICES else ""


def load_saved(settings: Any) -> bool:
    """At start: the choice made in the interface laid over the configuration. False = none, nothing changed."""
    gender = chosen(persons.of(settings.paths).root)
    if gender:
        apply(settings.agent, gender)
    return bool(gender)
