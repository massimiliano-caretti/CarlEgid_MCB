"""
The owner's global choice for the artifact capabilities he decides (Settings > Artifacts, owner only;
engine/api/routes/files/artifact_policy.py):

  ask         pages asking CarlEgid (runtime/ask.py)
  connectors  pages reading through CarlEgid's connectors (runtime/connectors.py)

Each is "ask" (the default, as before: the owner decides per artifact at its first use) or "never" (refused for
every artifact, whatever was decided per artifact; nothing per artifact is deleted, so "ask" again brings those
decisions back). Saved in <data_dir>/artifact_policy.json (written atomically); no file = "ask" for both.

    current(data_dir)            {"ask": "ask" | "never", "connectors": ...}
    save(data_dir, values)       the validated values, saved (PolicyError for a wrong one)
    refuse_if_never(data_dir, capability)   RuntimeRefused(403) when the owner chose "never"
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime import ASK, CONNECTORS
from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.core.i18n import msg

logger = logging.getLogger(__name__)

FILE_NAME = "artifact_policy.json"
CAPABILITIES = (ASK, CONNECTORS)
CHOICES = ("ask", "never")
DEFAULT = "ask"


class PolicyError(ValueError):
    """A value Settings cannot save; the message is shown to the user."""


def policy_file(data_dir: Any) -> Path:
    return Path(data_dir) / FILE_NAME


def current(data_dir: Any) -> dict[str, str]:
    values = {name: DEFAULT for name in CAPABILITIES}
    if data_dir is None:
        return values
    try:
        saved = json.loads(policy_file(data_dir).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return values
    except (OSError, ValueError) as exc:
        logger.warning("Artifact policy not read (%s): the defaults apply", exc)
        return values
    if isinstance(saved, dict):
        values.update({name: saved[name] for name in CAPABILITIES if saved.get(name) in CHOICES})
    return values


def save(data_dir: Any, values: dict[str, Any]) -> dict[str, str]:
    merged = current(data_dir)
    for name, choice in (values or {}).items():
        if name not in CAPABILITIES:
            raise PolicyError(msg("Unknown capability: {name}", name=str(name)[:40]))
        if choice not in CHOICES:
            raise PolicyError(msg("Choose one of: {choices}", choices=", ".join(CHOICES)))
        merged[name] = choice
    path = policy_file(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".artifact_policy.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(merged, out)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return merged


def refuse_if_never(data_dir: Any, capability: str) -> None:
    if current(data_dir).get(capability) != "never":
        return
    if capability == ASK:
        raise RuntimeRefused(403, msg("Applices asking CarlEgid are turned off in Settings > Applices"))
    raise RuntimeRefused(403, msg("Applices reading connectors are turned off in Settings > Applices"))
