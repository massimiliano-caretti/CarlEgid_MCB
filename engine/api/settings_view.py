"""
Less for a new person to read (UX-1, docs/documenti_di_piano/UX_COMPLEXITY.md): two fields of GET /api/config
(engine/api/routes/system/system.py) that the interface reads at start. Neither changes a setting.

  settings_view(services)   "simple" while the install is new, else "expert": the Settings view a browser starts in
                            when it holds no CarlEgid state of its own (interface/js/state/settings_view.js settles
                            it once, at that browser's first page load, and keeps it there). New = the chat database
                            holds no message yet, of any account. config/settings.local.yaml is no sign: the installer
                            (scripts/install/setup_carlegid.py) and the container (seed_settings.py) always write it.
  switched_off(settings)    the More entries that lead only to a feature switched off in its own setting (P2): the
                            interface leaves them out of the menus while it is off; the setting stays where it is and
                            the command palette still finds the entry. A feature out of the profile is not here: its
                            entries carry data-feature (css/features.css).
"""

from __future__ import annotations

from typing import Any


def settings_view(services: Any) -> str:
    """'simple' while no message is stored (a new install), 'expert' once one is, or when the database cannot tell."""
    database = getattr(services, "database", None)
    if database is None:
        return "expert"
    try:
        used = bool(database.query("SELECT 1 FROM messages LIMIT 1"))
    except Exception:                                    # noqa: BLE001 - no table yet, a locked file: as before
        return "expert"
    return "expert" if used else "simple"


def switched_off(settings: Any) -> list[str]:
    """The More entries (their names, interface/js/components/more_entries.js) whose own setting is off now."""
    from engine.api.compat import monitor

    off = []
    if monitor.configured_size(settings) <= 0:          # integrations.openai_api.monitor_size: 0 = the monitor off
        off.append("api-monitor")
    return off
