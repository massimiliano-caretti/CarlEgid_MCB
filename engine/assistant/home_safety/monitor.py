"""
The one entry point of home safety (HS4, HS10): the tools, the panel's routes, the checkup exam and the senses' hook
all go through a Monitor, one per data folder (monitor_for), so the armed state and the event model's memory are
shared in the process.

  status(settings)              the state: on / off, armed, each sense (switched, built, ready, what it needs), each
                                alert path, the decisions of the last day by kind, the last ones
  arm(settings, armed, by, away)  arms / disarms (persisted; the change itself is logged); away = the home is empty,
                                nobody should be there (the owner says so when arming: the intrusion sense, HS7)
  observe(settings, signals)    the event model over the signals of one reading: nothing unless home_safety is on
                                AND armed (an intrusion only while away); every decision logged; an alarm goes to
                                the alert stub (alerts.py)
  may_speak(now)                False inside the cooldown of the aggression path (HS6, HS8): she never speaks aloud
  events(settings, limit)       the logged decisions, newest first
  test_alert(settings, by)      exercises the alert path end to end (the stub) and logs it
  note(settings, row)           logs one labelled row that is not a signal (a voice check's outcome, a stream's state)
  last_counted(source, kinds)   the time of the last signal of those kinds the model COUNTED (a thud, for the long lie)

`settings` is the engine Settings (its home_safety section is read). Not a medical or certified
safety device; never calls an emergency number (alerts.py).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

from engine.assistant.home_safety import DISCLAIMER, alerts
from engine.assistant.home_safety.model import ModelState, decide
from engine.assistant.home_safety.signals import ALARM, SILENT_SOURCES, SOURCES, Signal, switched_on
from engine.assistant.home_safety.store import SafetyStore

logger = logging.getLogger(__name__)

LAST_SHOWN = 5
DAY = 86400.0


def section(settings: Any) -> Any:
    return getattr(settings, "home_safety", None)


def enabled(settings: Any) -> bool:
    return getattr(section(settings), "enabled", False) is True


def _retention(settings: Any) -> tuple[float, int]:
    hs = section(settings)
    return float(getattr(hs, "retention_days", 30)), int(getattr(hs, "max_events", 2000))


# ---------------------------------------------------------------------------
# The senses: switched on, built, ready (what each needs)
# ---------------------------------------------------------------------------

def sense_needs(settings: Any, name: str, away: bool = False) -> list[str]:
    """What a built sense still needs besides its switch ([] = ready)."""
    if name in ("distress_phrase", "distress_gesture", "interaction", "intrusion"):
        return later_needs(settings, name, away)
    if name == "sound":
        return sound_needs(settings)
    if name in ("pose", "long_lie"):
        from engine.assistant.home_safety import pose_watch

        needs = pose_watch.needs(settings)
        hs = section(settings)
        if name == "long_lie" and not switched_on(hs, "pose"):
            needs = ["home_safety.sense_pose", *needs]
        return needs
    if name == "voice_check":
        from engine.assistant.home_safety import voice_check

        return voice_check.needs(settings)
    return []


NO_LISTENER = "a listener for incident sounds (CarlEgid has none: the self's hearing is gone)"


def sound_needs(settings: Any) -> list[str]:
    """What the incident sounds still need besides their switch ([] = ready). Their listener was the self's hearing
    (its microphone sense and its sound classes), which CarlEgid does not have: the sound sense is never ready."""
    return [NO_LISTENER]


def later_needs(settings: Any, name: str, away: bool = False) -> list[str]:
    """What the senses of HS6-HS9 still need besides their switch ([] = ready)."""
    hs = section(settings)
    if name == "distress_phrase":
        from engine.assistant.home_safety import phrase

        return [] if any(phrase.usable(list(getattr(hs, "distress_phrases", None) or []))) \
            else ["home_safety.distress_phrases"]
    if name in ("distress_gesture", "interaction"):
        from engine.assistant.home_safety import skeletons

        return skeletons.needs(settings, name)
    if name == "intrusion":
        return [] if away else ["armed with the home empty (away)"]
    return []


def senses(settings: Any, away: bool = False) -> list[dict]:
    hs = section(settings)
    found = []
    for name, spec in SOURCES.items():
        if not spec.built:
            found.append({"name": name, "built": False, "item": spec.item, "on": False, "ready": False})
            continue
        needs = sense_needs(settings, name, away) if name == "sound" or switched_on(hs, name) else []  # probes only when on
        found.append({"name": name, "built": True, "item": spec.item, "setting": f"home_safety.{spec.setting}",
                      "on": switched_on(hs, name), "ready": switched_on(hs, name) and not needs, "needs": needs})
        if name == "pose" and switched_on(hs, name):
            from engine.assistant.home_safety.pose_streams import listing

            found[-1]["streams"] = listing()
    return found


# ---------------------------------------------------------------------------
# The monitor
# ---------------------------------------------------------------------------

class Monitor:
    def __init__(self, data_dir: Path | str):
        self.store = SafetyStore(data_dir)
        self.model = ModelState()
        self._lock = threading.Lock()
        self._armed: dict | None = None
        self._silent_until = 0.0

    def armed_state(self) -> dict:
        if self._armed is None:
            self._armed = self.store.state()
        return self._armed

    def armed(self) -> bool:
        return self.armed_state()["armed"] is True

    def _log(self, settings: Any, rows: list[dict], now: float) -> None:
        days, most = _retention(settings)
        try:
            self.store.append(rows, now, days, most)
        except OSError as exc:                        # a full disk never breaks the senses or a tool
            logger.warning("Home safety: the decisions could not be logged: %s", exc)

    def away(self) -> bool:
        """Armed with the home empty: nobody should be home (the intrusion sense reads only then, HS7)."""
        return self.armed() and self.armed_state().get("away") is True

    def may_speak(self, now: float | None = None) -> bool:
        """False inside the cooldown of a decision of the aggression path (HS6, HS8): she never speaks aloud then
        (the voice check of HS5 asks this before saying anything)."""
        return (time.time() if now is None else now) >= self._silent_until

    def arm(self, settings: Any, armed: bool, by: str, now: float | None = None, away: bool = False) -> dict:
        now = time.time() if now is None else now
        with self._lock:
            self._armed = self.store.set_armed(armed, now, by, away)
            self.model = ModelState()                 # a new watch starts with no memory of the last one
            self._silent_until = 0.0
        mark = {"at": now, "decision": "armed" if armed else "disarmed", "by": by}
        self._log(settings, [{**mark, "away": True} if armed and away else mark], now)
        return self.status(settings, now)

    def observe(self, settings: Any, signals: list[Signal], now: float | None = None) -> list[dict]:
        if not signals or not enabled(settings) or not self.armed():
            return []
        now = time.time() if now is None else now
        hs = section(settings)
        rows = []
        with self._lock:
            for signal in signals:
                if not switched_on(hs, signal.source):
                    continue
                if signal.source == "intrusion" and not self.away():
                    continue                          # intrusion only while nobody should be home (HS7)
                row = decide(self.model, signal, hs)
                if row.get("silent") or (signal.source in SILENT_SOURCES and row["decision"] != "dismissed"):
                    self._silent_until = max(self._silent_until,
                                             signal.at + float(getattr(hs, "cooldown_s", 120.0)))
                if row["decision"] == ALARM:
                    outcome = alerts.send(hs, row)
                    row["alert"] = outcome["status"]
                    logger.warning("Home safety ALARM (%s), alert %s", signal.kind, outcome["status"])
                rows.append(row)
        self._log(settings, rows, now)
        return rows

    def note(self, settings: Any, row: dict, now: float | None = None) -> None:
        """Logs one row of labels that is not a signal (a voice check, a second look, a look that failed)."""
        if enabled(settings) and self.armed():
            now = time.time() if now is None else now
            self._log(settings, [{"at": now, **row}], now)

    def last_counted(self, source: str, kinds: tuple[str, ...]) -> float | None:
        found = [self.model.counted.get(f"{source}:{kind}") for kind in kinds]
        found = [at for at in found if at is not None]
        return max(found) if found else None

    def events(self, settings: Any, limit: int = 50, now: float | None = None) -> list[dict]:
        days, most = _retention(settings)
        return self.store.events(limit, now, days, most)

    def test_alert(self, settings: Any, by: str, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        outcome = alerts.send(section(settings), {"at": now, "decision": "test_alert"}, test=True)
        self._log(settings, [{"at": now, "decision": "test_alert", "by": by, "alert": outcome["status"]}], now)
        logger.info("Home safety: test alert, %s", outcome["status"])
        return outcome

    def status(self, settings: Any, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        state = self.armed_state()
        on = enabled(settings)
        rows = self.events(settings, limit=10 ** 6, now=now) if on else []
        counts = Counter(row.get("decision") for row in rows if now - float(row.get("at") or 0) <= DAY)
        away = on and state["armed"] and state.get("away") is True
        return {"enabled": on, "armed": on and state["armed"], "away": away, "changed_at": state["changed_at"],
                "by": state["by"], "senses": senses(settings, away), "alert_paths": alerts.paths(section(settings)),
                "last_day": dict(sorted(counts.items())), "last": rows[:LAST_SHOWN], "disclaimer": DISCLAIMER}


_MONITORS: dict[str, Monitor] = {}
_MONITORS_LOCK = threading.Lock()


def monitor_for(data_dir: Path | str) -> Monitor:
    key = str(Path(data_dir).expanduser().resolve())
    with _MONITORS_LOCK:
        if key not in _MONITORS:
            _MONITORS[key] = Monitor(key)
        return _MONITORS[key]


def forget() -> None:
    """Drops the monitors of this process (tests)."""
    with _MONITORS_LOCK:
        _MONITORS.clear()


__all__ = ["NO_LISTENER", "Monitor", "enabled", "forget", "monitor_for", "section", "sense_needs", "senses", "sound_needs"]
