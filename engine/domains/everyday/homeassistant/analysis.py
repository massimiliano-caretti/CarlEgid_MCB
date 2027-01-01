"""
Numbers from Home Assistant's history, long-term statistics and energy preferences, computed here (never estimated by
the model), with CSV files and PNG charts.

History (the recorder's state changes): for each entity, the time spent in each state inside [start, end] (a state
lasts until the next change; the state at `start` is the first one HA returns), the "active" time (on / heat /
heating / cool / open / playing...; for a climate entity the time its hvac_action was heating or cooling when the
attributes are there), a per-day breakdown in Home Assistant's time zone, and for numeric sensors the time-weighted
mean, min, max, first and last values.

Statistics (recorder/statistics_during_period): rows per period (5minute / hour / day / week / month) with mean / min
/ max for measurements and change (consumption in the period) / sum for counters. Energy: the sources of the energy
dashboard (grid import / export, solar, battery, gas, water, individual devices) summed over the period from the
same statistics ("change").

Charts are drawn with Pillow (engine/formats/geodata/render.py line charts; the bar chart below); files go to the chat's outputs
folder with a new name (never overwriting).
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from engine.storage.output_names import free_file

ACTIVE_STATES = {"on", "heat", "heating", "cool", "cooling", "heat_cool", "dry", "fan_only", "open", "opening",
                 "playing", "home", "unlocked", "triggered", "cleaning", "detected", "active"}
CLIMATE_ACTIONS = {"heating", "cooling", "drying", "fan"}
PERIODS = ("5minute", "hour", "day", "week", "month")


def parse_time(value: Any, zone=None) -> float:
    """Epoch seconds of an ISO string (a naive one in `zone`, else UTC), or of a number in seconds / ms."""
    if isinstance(value, (int, float)):
        return float(value) / 1000.0 if value > 1e11 else float(value)
    text = str(value or "").strip()
    if not text:
        raise ValueError("empty time")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone or timezone.utc)
    return moment.timestamp()


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def zone(name: str | None):
    try:
        return ZoneInfo(name) if name else timezone.utc
    except Exception:
        return timezone.utc


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


@dataclass
class EntityHistory:
    entity_id: str
    seconds_by_state: dict[str, float] = field(default_factory=dict)
    active_seconds: float = 0.0
    active_by_day: dict[str, float] = field(default_factory=dict)       # local date -> seconds active
    changes: int = 0
    numeric: dict[str, float] = field(default_factory=dict)             # mean / min / max / first / last
    points: list[tuple[float, float]] = field(default_factory=list)     # (epoch, value) for numeric sensors
    active_rule: str = "state"                                          # "state" or "hvac_action"
    unit: str = ""


def _active(entity_id: str, item: dict, rule: str) -> bool:
    if rule == "hvac_action":
        return str((item.get("attributes") or {}).get("hvac_action") or "") in CLIMATE_ACTIONS
    return str(item.get("state")) in ACTIVE_STATES


def _split_by_day(begin: float, end: float, tz) -> list[tuple[str, float]]:
    parts = []
    while begin < end:
        local = datetime.fromtimestamp(begin, tz)
        midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        cut = min(end, midnight.timestamp())
        parts.append((local.date().isoformat(), cut - begin))
        begin = cut
    return parts


def summarize_history(entity_id: str, items: list[dict], start: float, end: float, tz=timezone.utc) -> EntityHistory:
    """The computed summary of one entity's history list (as /api/history/period returns it)."""
    result = EntityHistory(entity_id)
    timed = []
    for item in items or ():
        try:
            moment = parse_time(item.get("last_changed") or item.get("last_updated"))
        except ValueError:
            continue
        if moment <= end:                              # a change after the period is not part of it
            timed.append((moment, item))
    timed.sort(key=lambda row: row[0])
    # of the changes up to `start` only the last one is the state AT start: the earlier ones (an export, a longer
    # list) would otherwise add their values to min / max / first
    before = [index for index, (moment, _item) in enumerate(timed) if moment <= start]
    if before:
        timed = timed[before[-1]:]
    rows = [(max(moment, start), item) for moment, item in timed]
    first_attributes = next((item.get("attributes") for _, item in rows if item.get("attributes")), {}) or {}
    result.unit = str(first_attributes.get("unit_of_measurement") or "")
    if entity_id.startswith("climate.") and any("hvac_action" in (item.get("attributes") or {}) for _, item in rows):
        result.active_rule = "hvac_action"
    weighted, weight = 0.0, 0.0
    values = []
    for index, (moment, item) in enumerate(rows):
        until = rows[index + 1][0] if index + 1 < len(rows) else end
        until = min(until, end)
        span = max(0.0, until - moment)
        state = str(item.get("state"))
        result.seconds_by_state[state] = result.seconds_by_state.get(state, 0.0) + span
        if index:
            result.changes += 1
        if _active(entity_id, item, result.active_rule) and span:
            result.active_seconds += span
            for day, seconds in _split_by_day(moment, until, tz):
                result.active_by_day[day] = result.active_by_day.get(day, 0.0) + seconds
        number = _number(state)
        if number is not None:
            values.append(number)
            result.points.append((moment, number))
            weighted += number * span
            weight += span
    if values:
        result.numeric = {"min": min(values), "max": max(values), "first": values[0], "last": values[-1],
                          "mean": weighted / weight if weight else sum(values) / len(values)}
    return result


def hours(seconds: float) -> str:
    return f"{seconds / 3600:.2f} h"


def history_lines(summary: EntityHistory) -> list[str]:
    lines = [f"{summary.entity_id}: {summary.changes} changes"]
    if summary.numeric:
        n = summary.numeric
        unit = f" {summary.unit}" if summary.unit else ""
        lines.append(f"  time-weighted mean {n['mean']:.2f}{unit}, min {n['min']:g}{unit}, max {n['max']:g}{unit}, "
                     f"first {n['first']:g}{unit}, last {n['last']:g}{unit}")
    else:
        states = sorted(summary.seconds_by_state.items(), key=lambda kv: -kv[1])
        lines.append("  time per state: " + ", ".join(f"{state} {hours(s)}" for state, s in states[:12]))
        what = "heating/cooling (hvac_action)" if summary.active_rule == "hvac_action" else "active (on/open/heat...)"
        lines.append(f"  {what}: {hours(summary.active_seconds)}")
        if summary.active_by_day:
            lines.append("  per day: " + ", ".join(f"{day} {hours(s)}" for day, s in sorted(summary.active_by_day.items())))
    return lines


# --------------------------------------------------------------------------- #
# Statistics and energy
# --------------------------------------------------------------------------- #

STAT_FIELDS = ("mean", "min", "max", "change", "sum", "state")


def statistics_rows(stats: dict[str, list[dict]], tz=timezone.utc) -> list[dict]:
    rows = []
    for statistic_id, items in sorted((stats or {}).items()):
        for item in items or ():
            try:
                start = parse_time(item.get("start"))
            except ValueError:
                continue
            row = {"statistic_id": statistic_id, "start": datetime.fromtimestamp(start, tz).isoformat()}
            for key in STAT_FIELDS:
                if item.get(key) is not None:
                    row[key] = _number(item.get(key))
            rows.append(row)
    return rows


def statistics_totals(rows: list[dict]) -> dict[str, dict[str, float]]:
    """Per statistic: total change, mean of means, min of mins, max of maxes, number of periods."""
    totals: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = totals.setdefault(row["statistic_id"], {"periods": 0})
        entry["periods"] += 1
        if row.get("change") is not None:
            entry["change"] = entry.get("change", 0.0) + row["change"]
        if row.get("mean") is not None:
            entry.setdefault("_means", []).append(row["mean"])
        if row.get("min") is not None:
            entry["min"] = min(entry.get("min", row["min"]), row["min"])
        if row.get("max") is not None:
            entry["max"] = max(entry.get("max", row["max"]), row["max"])
    for entry in totals.values():
        means = entry.pop("_means", None)
        if means:
            entry["mean"] = sum(means) / len(means)
    return totals


def energy_sources(prefs: dict) -> list[tuple[str, str]]:
    """(label, statistic id) of every source / device of the energy dashboard preferences."""
    found = []
    for source in (prefs or {}).get("energy_sources") or ():
        kind = str(source.get("type") or "")
        if kind == "grid":
            for flow in source.get("flow_from") or ():
                if flow.get("stat_energy_from"):
                    found.append(("grid import", flow["stat_energy_from"]))
            for flow in source.get("flow_to") or ():
                if flow.get("stat_energy_to"):
                    found.append(("grid export", flow["stat_energy_to"]))
        elif kind == "battery":
            if source.get("stat_energy_from"):
                found.append(("battery discharge", source["stat_energy_from"]))
            if source.get("stat_energy_to"):
                found.append(("battery charge", source["stat_energy_to"]))
        elif source.get("stat_energy_from"):
            found.append((kind or "source", source["stat_energy_from"]))
    for device in (prefs or {}).get("device_consumption") or ():
        if device.get("stat_consumption"):
            found.append(("device", device["stat_consumption"]))
    return found


def energy_report(prefs: dict, totals: dict[str, dict[str, float]], units: dict[str, str]) -> list[str]:
    lines = []
    by_kind: dict[str, float] = {}
    for label, statistic_id in energy_sources(prefs):
        change = totals.get(statistic_id, {}).get("change")
        unit = units.get(statistic_id, "")
        if change is None:
            lines.append(f"{label}: {statistic_id}: no statistics in the period")
            continue
        lines.append(f"{label}: {statistic_id}: {change:.3f} {unit}".rstrip())
        if label in ("grid import", "grid export", "solar", "battery charge", "battery discharge"):
            by_kind[label] = by_kind.get(label, 0.0) + change
    if "grid import" in by_kind or "solar" in by_kind:
        consumed = (by_kind.get("grid import", 0.0) + by_kind.get("solar", 0.0) - by_kind.get("grid export", 0.0)
                    + by_kind.get("battery discharge", 0.0) - by_kind.get("battery charge", 0.0))
        lines.append(f"home consumption (grid import + solar - export + battery out - battery in): {consumed:.3f}")
        if by_kind.get("solar"):
            self_used = by_kind["solar"] - by_kind.get("grid export", 0.0)
            lines.append(f"solar self-consumption: {100 * self_used / by_kind['solar']:.1f} % of the solar production")
    return lines


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def new_path(folder: Path, stem: str, suffix: str) -> Path:
    return free_file(folder, stem, suffix, separator="-")


def write_csv(rows: list[dict], target: Path) -> Path:
    headers: list[str] = []
    for row in rows:
        headers += [key for key in row if key not in headers]
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    return target


def line_chart(series: dict[str, list[tuple[float, float]]], units: dict[str, str], target: Path, title: str) -> Path:
    """One panel per numeric series against hours from the first point."""
    from engine.formats.geodata.render import line_charts

    origin = min(t for points in series.values() for t, _ in points)
    panels = [(f"{name} ({units.get(name, '')})".replace(" ()", ""), [(t - origin) / 3600 for t, _ in points],
               [v for _, v in points]) for name, points in series.items() if points]
    return line_charts(panels, f"hours from {iso(origin)[:16]} UTC", target, title=title)


def bar_chart(labels: list[str], values: list[float], unit: str, target: Path, title: str) -> Path:
    """A simple bar chart (per day / period totals) drawn with Pillow."""
    from PIL import Image, ImageDraw

    from engine.formats.geodata.render import BACKGROUND, PALETTE, _font

    if not values:
        raise ValueError("no values to draw")
    scale = 2
    width, height = max(480, 60 + 46 * len(values)) * scale, 360 * scale
    left, right, top, bottom = 70 * scale, 20 * scale, 40 * scale, 70 * scale
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    font, small = _font(13 * scale), _font(10 * scale)
    draw.text((left, 12 * scale), title[:120], fill=(40, 40, 40), font=font)
    high = max(max(values), 0.0) or 1.0
    slot = (width - left - right) / len(values)
    base = height - bottom
    draw.line((left, base, width - right, base), fill=(160, 160, 160), width=scale)
    for index, (label, value) in enumerate(zip(labels, values)):
        x0 = left + index * slot + slot * 0.15
        x1 = left + (index + 1) * slot - slot * 0.15
        y = base - max(value, 0.0) / high * (base - top - 20 * scale)
        draw.rectangle((x0, y, x1, base), fill=PALETTE[0])
        draw.text((x0, y - 14 * scale), f"{value:.1f}", fill=(60, 60, 60), font=small)
        draw.text((x0, base + 6 * scale), label[-10:], fill=(90, 90, 90), font=small)
    draw.text((8 * scale, top), unit, fill=(90, 90, 90), font=small)
    image = image.resize((width // scale, height // scale), Image.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG", optimize=True)
    return target
