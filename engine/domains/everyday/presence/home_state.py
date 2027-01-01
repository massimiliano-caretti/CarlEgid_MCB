"""
The home's state in the "here and now" note (presence.home_state_note, off by default): one line with what the last
read of Home Assistant showed (engine/domains/everyday/homeassistant/last_read.py) and how long ago, e.g.

    - Home as last read from Home Assistant 4 min ago (not read again for this note): lights on: Kitchen, Desk lamp;
      open: Bathroom window; unlocked: Front door

  - owner turns only, and only when the turn's model runs on this computer or the home network: home data never
    goes to a remote model (the same rule as homeassistant/access.open_session);
  - Home Assistant is never contacted and its module never imported here: no read in this process = no line;
  - a read older than MAX_AGE_S says nothing (an old state would read as the present).
"""

from __future__ import annotations

import sys
import time
from typing import Any

from engine.core.service_views import SettingsView

LAST_READ_MODULE = "engine.domains.everyday.homeassistant.last_read"
MAX_AGE_S = 30 * 60
MAX_NAMES = 4


def model_is_local(services: SettingsView, model: Any) -> bool:
    """The turn's model (a name, or the model's info with .name / .source) runs here or on the home network."""
    if model is None:
        return False
    name = model if isinstance(model, str) else getattr(model, "name", "")
    if not name or (not isinstance(model, str) and str(getattr(model, "source", "") or "") == "remote"):
        return False                                    # the user's OpenAI-compatible endpoint: treated as remote
    from engine.formats.medical_imaging.health import remote_chat_model

    return not remote_chat_model(getattr(services, "settings", None), name)


def _when(age_s: float) -> str:
    minutes = int(age_s // 60)
    return "less than a minute ago" if minutes < 1 else f"{minutes} min ago"


def lines(services: SettingsView, settings: Any, user_id: str | None, model: Any) -> list[str]:
    """The note's home line, or [] (off, a network user, no recent read, a remote model)."""
    if user_id is not None or not getattr(settings, "home_state_note", False):
        return []
    module = sys.modules.get(LAST_READ_MODULE)
    snapshot = getattr(module, "SNAPSHOT", None)
    if snapshot is None:
        return []
    age = time.monotonic() - snapshot.read_at
    if not 0 <= age <= MAX_AGE_S or not model_is_local(services, model):
        return []
    groups: dict[str, list[str]] = {}
    for kind, label in snapshot.items.values():
        groups.setdefault(kind, []).append(label)
    parts = []
    for kind in module.KINDS:
        names = sorted(groups.get(kind, ()))
        if names:
            more = f" and {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else ""
            parts.append(f"{kind}: {', '.join(names[:MAX_NAMES])}{more}")
    head = f"- Home as last read from Home Assistant {_when(age)} (not read again for this note; ha_state reads it now)"
    return [head + ": " + ("; ".join(parts) if parts else "no light on, nothing open or unlocked")]
