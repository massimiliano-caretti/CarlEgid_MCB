"""
The grammatical gender CarlEgid uses about herself, chosen in the interface (the owner's request of 2026-10-23: at the
first start choose Masculine, Feminine or Neutral-machine; his own is feminine).

The choice is saved in <data_dir>/assistant_identity.json (0600, atomically) and laid over the configuration at start
and at once when saved (like engine/sandbox/network/settings.py): agent.assistant_gender takes it, and every reader
(assistant_identity.gender_line, gender_agreement) works unchanged. Without the file the configuration decides, as
before (agent.assistant_gender, neutral by default: the prompts byte-identical).

  feminine   one line: she speaks of herself in the feminine; the Italian agreement fix (agent.gender_agreement_fix)
             is switched on with it
  masculine  one line: in the masculine
  machine    one line: as a machine, without a grammatical gender ("ho finito", "il sistema è pronto")
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from engine.core import persons
from engine.core.platform.os_support import protect_secret_file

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
        agent.gender_agreement_fix = True                 # her Italian self-references kept feminine


def chosen(data_dir: Path) -> str:
    """The saved choice ("" when none, or the file is not valid)."""
    path = settings_file(data_dir)
    try:
        value = str(json.loads(path.read_text(encoding="utf-8")).get("gender") or "") if path.exists() else ""
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("Ignoring %s: %s", path, exc)
        return ""
    return value if value in CHOICES else ""


def save(data_dir: Path, agent: Any, gender: str) -> None:
    """Writes the choice (0600, atomically) and applies it to the running settings. ValueError for another value."""
    if gender not in CHOICES:
        raise ValueError(gender)
    target = settings_file(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"gender": gender}))
            handle.flush()
            os.fsync(handle.fileno())
        protect_secret_file(temporary)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)          # our own temporary file, never a user file
        raise
    apply(agent, gender)


def load_saved(settings: Any) -> bool:
    """At start: the choice made in the interface laid over the configuration. False = none, nothing changed."""
    gender = chosen(persons.of(settings.paths).root)
    if gender:
        apply(settings.agent, gender)
    return bool(gender)
