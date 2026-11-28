"""
The hook of the self's senses (engine/assistant/personality/sensing.py) for home safety (HS1):

  with_incidents(config, settings)    the personality config the capture uses, asking hearing.classify() for the
                                      incident classes too (hearing_incidents) -- only with home_safety.enabled and
                                      home_safety.sense_sounds on; otherwise the SAME object (byte-identical)
  sensed(settings, data_dir, ...)     one reading's measures to the monitor (nothing unless on and armed); never
                                      raises: a safety failure never breaks the senses

The sample is the senses' own 1 s window every personality.senses_period_s: the audio stays in memory and is dropped
by senses.listen; only the labels reach here.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from engine.assistant.home_safety import monitor, sounds
from engine.assistant.home_safety.signals import switched_on

logger = logging.getLogger(__name__)


def listening(settings: Any) -> bool:
    """home_safety.enabled and its sound sense on."""
    return monitor.enabled(settings) and switched_on(monitor.section(settings), sounds.SOURCE)


class _Incidents:
    """The personality config with the incident classes asked of the hearing (hearing.classify)."""

    def __init__(self, config: Any):
        self._config = config

    def __getattr__(self, name: str) -> Any:
        return True if name == "hearing_incidents" else getattr(self._config, name)


def with_incidents(config: Any, settings: Any) -> Any:
    return _Incidents(config) if listening(settings) else config


def sensed(settings: Any, data_dir: Path | str | None, measures: dict, now: float) -> list[dict]:
    """The decisions of one reading (logged by the monitor), [] when off, disarmed or nothing was heard."""
    if data_dir is None or not listening(settings) or "incident_classes" not in (measures or {}):
        return []
    try:
        found = sounds.signals_of(monitor.section(settings), measures, now)
        return monitor.monitor_for(data_dir).observe(settings, found, now) if found else []
    except Exception as exc:                          # never break the senses
        logger.warning("Home safety: a reading was not observed: %s", exc)
        return []


__all__ = ["listening", "sensed", "with_incidents"]
