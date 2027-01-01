"""Helpers shared by the tools."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from engine.formats.health.privacy import mark_health_data
from engine.tools.framework.base import ToolContext
from engine.domains.framework.domain_tool import DomainTool, finish

_finish = finish                     # imported by the sibling modules


EMPTY_STORE = ("No Garmin data on this computer yet. Import it first with garmin_import (the watch over USB, a folder "
               "of FIT files, a Gadgetbridge database or a Garmin Connect export), or sync Garmin Connect "
               "(online, only with the user's OK).")
SOURCES_LINE = "Sources: {sources}. Days stored: {first} .. {last} ({days} days), {activities} activities."


def _agent():
    from engine.domains.everyday.garmin.agent import AGENT
    return AGENT


def garmin_settings(settings):
    from engine.core.settings import GarminSettings

    return getattr(settings, "garmin", None) or GarminSettings()


_stores: dict[tuple[str, str], object] = {}


def store_for(settings):
    """The local store of this engine (one object per path and time zone)."""
    from engine.domains.everyday.garmin.store import GarminStore, local_zone

    config = garmin_settings(settings)
    path = Path(config.store_path).expanduser() if config.store_path else \
        Path(settings.paths.data_dir) / "garmin" / "health.sqlite3"
    key = (str(path), str(config.timezone or ""))
    if key not in _stores:
        _stores[key] = GarminStore(path, local_zone(config.timezone))
    return _stores[key]


def today_of(store) -> date:
    return datetime.now(store.zone).date()


def _outputs(context: ToolContext) -> Path:
    return context.workspace / "outputs"


def _limits(store, settings, day: date) -> dict:
    from engine.domains.everyday.garmin.analysis import heart_limits

    config = garmin_settings(settings)
    return heart_limits(store, day, float(config.max_hr or 0), float(config.resting_hr or 0))


def _metrics(arguments: dict, default) -> list[str]:
    raw = arguments.get("metrics")
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,\s]+", raw) if part]
    return [str(m) for m in raw] if isinstance(raw, list) and raw else list(default)


def _stored_line(store) -> str:
    counts = store.counts()
    return SOURCES_LINE.format(sources=", ".join(counts["sources"]) or "-", first=counts["first_day"] or "-",
                               last=counts["last_day"] or "-", days=counts["days"] or 0,
                               activities=counts["activities"])


def _is_empty(store) -> bool:
    counts = store.counts()
    return not counts["days"] and not counts["activities"]


class _GarminTool(DomainTool):
    group = "health"
    owner_only = True

    def mark(self, context: ToolContext) -> None:
        mark_health_data(context, source="Garmin data")


def _summary_lines(summaries: dict) -> list[str]:
    return [f"- {s.text()}" for s in summaries.values()]


def _activities_around(store, settings, day: date) -> list[str]:
    from engine.domains.everyday.garmin.analysis import day_start, fmt_duration, trimp

    limits = _limits(store, settings, day)
    lines = []
    for activity in store.activities(day_start(day - timedelta(days=1), store), day_start(day + timedelta(days=1), store)):
        load = trimp(activity.get("hr_seconds") or {}, limits.get("rest_hr"), limits.get("max_hr"),
                     limits.get("gender") or "")
        when = datetime.fromtimestamp(activity["start"], store.zone).strftime("%Y-%m-%d %H:%M")
        lines.append(f"- {when} {activity.get('sport') or 'activity'} {fmt_duration(activity.get('duration_s'))}"
                     + (f", TRIMP {load:.0f}" if load else "")
                     + (f", training effect {activity['training_effect']:.1f}" if activity.get("training_effect") else ""))
    return lines


def day_text(store, settings, day: date) -> str:
    from engine.domains.everyday.garmin.analysis import day_view
    from engine.domains.everyday.garmin.store import DAILY_UNITS, HRV_STATUS_NAMES

    rows = day_view(store, day)
    if not rows:
        return f"{day}: nothing stored for this day."
    lines = [f"{day} (the night that ended this morning counts for this day):"]
    for row in rows:
        unit = DAILY_UNITS.get(row["metric"], "")
        value = HRV_STATUS_NAMES.get(int(row["value"]), row["value"]) if row["metric"] == "hrv_status" else \
            f"{row['value']:g} {unit}".strip()
        base = (f"; your usual {row['baseline']:.1f} (median of {row['baseline_n']} days before)"
                if row["baseline"] is not None and row["metric"] != "hrv_status" else "")
        lines.append(f"- {row['metric']}: {value}{base} [{row['source']}]")
    around = _activities_around(store, settings, day)
    if around:
        lines.append("Activities of the day before and of this day:")
        lines += around
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Training
# --------------------------------------------------------------------------- #

def _find_activity(store, key: str):
    if not key:
        return None
    found = store.activity(key)
    if found or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", key[:10]):
        return found
    from engine.domains.everyday.garmin.analysis import day_start

    day = date.fromisoformat(key[:10])
    items = store.activities(day_start(day, store), day_start(day + timedelta(days=1), store))
    return items[0] if items else None
