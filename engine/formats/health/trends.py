"""
Trends over the years of lab results and home measurements, computed by code (engine/formats/health/records.py data).

  lab_series(record, "glucose", unit="")   every stored result of the analyte, converted to ONE unit (the unit of the
                                           most recent result unless one is asked) through engine/formats/health/units.py;
                                           results that cannot be converted are listed apart, never mixed in
  measure_series(record, "systolic")       a home measurement (per reading; Apple Health values are daily means)
  statistics(points)                       first / last / min / max / mean, change, the least-squares slope per year
                                           (3 points or more over at least 30 days), out-of-range count
  chart(series, target)                    a PNG: one line per series, out-of-range points marked, the report's latest
                                           reference range as a band (Pillow; a picture of the values, no comment)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from engine.formats.health import units
from engine.formats.health.labs import BY_KEY, analyte_info, recognise
from engine.formats.health.records import MEASURES

COLOURS = ((31, 119, 180), (214, 39, 40), (44, 160, 44), (148, 103, 189))
FLAG_COLOUR = (214, 39, 40)
BAND_COLOUR = (220, 240, 220)


@dataclass
class Series:
    label: str
    unit: str
    points: list[tuple[str, float, str]] = field(default_factory=list)   # (ISO date, value, computed flag)
    low: float | None = None                                              # latest reference range, in `unit`
    high: float | None = None
    excluded: list[str] = field(default_factory=list)                     # results not convertible to `unit`
    conversions: list[str] = field(default_factory=list)                  # rules applied (once each)


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def lab_series(record: dict, analyte: str, unit: str = "") -> Series:
    """The results of one analyte (key, alias or the name written on the report), in one unit, oldest first."""
    info = analyte_info(analyte) or recognise(analyte)
    wanted = info.key if info else ""
    name = str(analyte or "").strip().lower()
    rows = [r for r in record.get("labs", []) if (wanted and r.get("analyte") == wanted) or
            (not wanted and str(r.get("name", "")).strip().lower() == name)]
    rows = [r for r in rows if _day(r.get("date", ""))]
    rows.sort(key=lambda r: r["date"])
    if not rows:
        return Series(info.name if info else analyte, unit)
    target = unit or rows[-1].get("unit", "")
    series = Series(info.name if info else rows[-1].get("name", analyte), target)
    latest = None                                       # the most recent result in the series (its range is drawn)
    for row in rows:
        value, source = float(row["value"]), row.get("unit", "")
        try:
            if source.strip() != target.strip():
                converted = units.convert(value, source, target, wanted)
                value = converted.value
                rule = f"{source} -> {target}: {converted.rule}"
                if rule not in series.conversions:
                    series.conversions.append(rule)
        except units.UnitError as exc:
            series.excluded.append(f"{row['date']} {row['value']} {source} ({exc})")
            continue
        series.points.append((row["date"][:10], value, row.get("flag", "?")))
        latest = row
    if latest is None:
        return series
    for attribute in ("low", "high"):
        bound = latest.get(attribute)
        if bound is None:
            continue
        try:
            converted = bound if latest.get("unit", "") == target else \
                units.convert(float(bound), latest.get("unit", ""), target, wanted).value
        except units.UnitError:
            continue
        setattr(series, attribute, converted)
    return series


def measure_series(record: dict, kind: str) -> Series:
    label, unit = MEASURES.get(kind, (kind, ""))
    rows = sorted((m for m in record.get("measures", []) if m.get("kind") == kind and _day(m.get("time", ""))),
                  key=lambda m: m["time"])
    return Series(label, unit, [(m["time"][:10], float(m["value"]), "") for m in rows])


def statistics(series: Series) -> dict:
    points = series.points
    if not points:
        return {"count": 0}
    values = [v for _, v, _ in points]
    first, last = points[0], points[-1]
    result = {"count": len(points), "unit": series.unit, "first": {"date": first[0], "value": units.rounded(first[1], 4)},
              "last": {"date": last[0], "value": units.rounded(last[1], 4)},
              "min": units.rounded(min(values), 4), "max": units.rounded(max(values), 4),
              "mean": units.rounded(sum(values) / len(values), 4),
              "change": units.rounded(last[1] - first[1], 4),
              "out_of_range": sum(1 for _, _, flag in points if flag in ("H", "L"))}
    if first[1]:
        result["change_percent"] = round((last[1] - first[1]) / abs(first[1]) * 100, 1)
    days = [(_day(d) - _day(first[0])).days for d, _, _ in points]
    if len(points) >= 3 and days[-1] >= 30:
        mean_x, mean_y = sum(days) / len(days), sum(values) / len(values)
        spread = sum((x - mean_x) ** 2 for x in days)
        if spread:
            slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(days, values)) / spread
            result["slope_per_year"] = units.rounded(slope * 365.25, 3)
    if series.low is not None or series.high is not None:
        result["latest_reference_range"] = {"low": series.low, "high": series.high}
    return result


def chart(series: list[Series], target: Path, title: str, width: int = 1000, height: int = 520) -> Path:
    """Lines of values over time (dates in proportion), flagged points in red, the latest reference range as a band."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.load_default(size=14)
    except TypeError:
        font = ImageFont.load_default()
    points = [(_day(d), v) for s in series for d, v, _ in s.points]
    if not points:
        raise ValueError("nothing to draw")
    bounds = [b for s in series for b in (s.low, s.high) if b is not None]
    first, last = min(p[0] for p in points), max(p[0] for p in points)
    low, high = min([p[1] for p in points] + bounds), max([p[1] for p in points] + bounds)
    if high - low < 1e-9:
        low, high = low - 1, high + 1
    pad = (high - low) * 0.08
    low, high = low - pad, high + pad
    left, right, top, bottom = 80, 20, 40, 60
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    span = max((last - first).days, 1)

    def xy(day: date, value: float) -> tuple[float, float]:
        return (left + (day - first).days / span * (width - left - right),
                top + (high - value) / (high - low) * (height - top - bottom))

    for s in series[:1]:
        if s.low is not None or s.high is not None:
            _, y_top = xy(first, s.high if s.high is not None else high)
            _, y_bottom = xy(first, s.low if s.low is not None else low)
            draw.rectangle((left, y_top, width - right, y_bottom), fill=BAND_COLOUR)
    for step in range(6):
        value = low + (high - low) * step / 5
        _, y = xy(first, value)
        draw.line((left, y, width - right, y), fill=(225, 225, 225))
        draw.text((5, y - 7), f"{units.rounded(value, 3):g}", fill="black", font=font)
    draw.text((left, 10), f"{title} ({series[0].unit})" if series[0].unit else title, fill="black", font=font)
    draw.text((left, height - bottom + 8), first.isoformat(), fill="black", font=font)
    draw.text((width - right - 90, height - bottom + 8), last.isoformat(), fill="black", font=font)
    for index, s in enumerate(series):
        colour = COLOURS[index % len(COLOURS)]
        coords = [(xy(_day(d), v), flag) for d, v, flag in s.points]
        if len(coords) > 1:
            draw.line([c for c, _ in coords], fill=colour, width=2)
        for (x, y), flag in coords:
            fill = FLAG_COLOUR if flag in ("H", "L") else colour
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=fill)
        draw.text((left + 10 + index * 220, height - 25), s.label[:28], fill=colour, font=font)
    if any(s.low is not None or s.high is not None for s in series[:1]):
        draw.text((width - right - 330, height - 25), "green band: latest reference range", fill=(60, 120, 60),
                  font=font)
    image.save(target)
    return target


def known_targets(record: dict) -> dict:
    """What can be charted: analytes (with counts) and measurement kinds."""
    analytes: dict[str, int] = {}
    for row in record.get("labs", []):
        key = row.get("analyte") or row.get("name", "?")
        analytes[key] = analytes.get(key, 0) + 1
    kinds: dict[str, int] = {}
    for row in record.get("measures", []):
        kinds[row.get("kind", "?")] = kinds.get(row.get("kind", "?"), 0) + 1
    return {"analytes": {(BY_KEY[k].name if k in BY_KEY else k): n for k, n in sorted(analytes.items())},
            "analyte_keys": sorted(analytes), "measures": kinds}
