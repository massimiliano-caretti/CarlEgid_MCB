"""
Exports of the Garmin data: CSV tables, trend charts (PNG drawn with Pillow by engine/formats/geodata/render.line_charts), and
the monthly report (one self-contained HTML file with its charts embedded; print it to PDF from the browser).
Every number comes from analysis.py; the files go to the chat's outputs folder under new names.
"""

from __future__ import annotations

import base64
import csv
import html
from datetime import date, timedelta
from pathlib import Path

from engine.domains.everyday.garmin import analysis
from engine.domains.everyday.garmin.store import DAILY_UNITS, GarminStore, day_of
from engine.security.privacy.sensitive import NOT_A_MEDICAL_DEVICE


def _days(first: date, last: date) -> list[str]:
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def daily_rows(store: GarminStore, first: date, last: date, metrics: list[str]) -> list[dict]:
    columns = {m: analysis.series(store, m, first, last) for m in metrics}
    return [{"day": day, **{m: columns[m].get(day) for m in metrics}} for day in _days(first, last)]


def write_daily_csv(store: GarminStore, first: date, last: date, metrics: list[str], target: Path) -> Path:
    rows = daily_rows(store, first, last, metrics)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["day"] + metrics)
        writer.writeheader()
        writer.writerows(rows)
    return target


ACTIVITY_FIELDS = ("date", "sport", "name", "duration_s", "distance_m", "avg_hr", "max_hr", "calories", "ascent_m",
                   "training_effect", "anaerobic_effect", "training_load", "source")


def write_activities_csv(store: GarminStore, start_ts: int, end_ts: int, target: Path) -> Path:
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=ACTIVITY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for activity in store.activities(start_ts, end_ts):
            writer.writerow({**activity, "date": day_of(activity["start"], store.zone)})
    return target


def trend_chart(store: GarminStore, first: date, last: date, metrics: list[str], target: Path,
                width: int = 1000) -> Path:
    from engine.formats.geodata.render import line_charts

    days = _days(first, last)
    xs = list(range(len(days)))
    panels = []
    for metric in metrics:
        values = analysis.series(store, metric, first, last)
        unit = DAILY_UNITS.get(metric, "")
        panels.append((f"{metric} ({unit})" if unit else metric, xs, [values.get(day) for day in days]))
    return line_charts(panels, f"days from {first.isoformat()} to {last.isoformat()}", target, width,
                       f"Garmin data {first.isoformat()} .. {last.isoformat()}")


def _cell(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.1f}"
    return html.escape(str(value))


def monthly_report(store: GarminStore, first: date, last: date, target: Path, chart: Path | None,
                   limits: dict, alerts: list[dict]) -> Path:
    """The HTML report of a period (normally a month) compared with the period of the same length before it."""
    span = (last - first).days + 1
    before = (first - timedelta(days=span), first - timedelta(days=1))
    rows = analysis.compare(store, list(analysis.DASHBOARD_METRICS), (first, last), before)
    parts = [f"<h1>Garmin report {first.isoformat()} .. {last.isoformat()}</h1>",
             f"<p class='note'>{html.escape(NOT_A_MEDICAL_DEVICE)} Data stays on this computer.</p>",
             "<h2>Health</h2><table><tr><th>metric</th><th>mean</th><th>median</th><th>min</th><th>max</th>"
             "<th>days</th><th>previous period</th><th>change</th></tr>"]
    for row in rows:
        a, b = row["a"], row["b"]
        unit = DAILY_UNITS.get(row["metric"], "")
        change = f"{row['change']:+.1f} ({row['pct']:+.0f}%)" if row["pct"] is not None else "-"
        parts.append(f"<tr><td>{html.escape(row['metric'])} {html.escape(unit)}</td><td>{_cell(a.mean)}</td>"
                     f"<td>{_cell(a.median)}</td><td>{_cell(a.minimum)}</td><td>{_cell(a.maximum)}</td>"
                     f"<td>{a.n}</td><td>{_cell(b.mean)}</td><td>{change}</td></tr>")
    parts.append("</table>")
    if chart is not None and chart.exists():
        encoded = base64.b64encode(chart.read_bytes()).decode("ascii")
        parts.append(f"<img alt='trends' src='data:image/png;base64,{encoded}'>")
    start_ts, end_ts = analysis.day_start(first, store), analysis.day_start(last + timedelta(days=1), store)
    activities = store.activities(start_ts, end_ts)
    parts.append(f"<h2>Training ({len(activities)} activities)</h2><table><tr><th>date</th><th>sport</th>"
                 "<th>duration</th><th>distance m</th><th>avg HR</th><th>TRIMP</th></tr>")
    for activity in activities:
        load = analysis.trimp(activity.get("hr_seconds") or {}, limits.get("rest_hr"), limits.get("max_hr"),
                              limits.get("gender") or "")
        distance = round(activity["distance_m"]) if activity.get("distance_m") else None
        parts.append(f"<tr><td>{day_of(activity['start'], store.zone)}</td><td>{_cell(activity.get('sport'))}</td>"
                     f"<td>{analysis.fmt_duration(activity.get('duration_s'))}</td><td>{_cell(distance)}</td>"
                     f"<td>{_cell(activity.get('avg_hr'))}</td><td>{_cell(load)}</td></tr>")
    parts.append("</table>")
    status = analysis.load_status(store, last, limits)
    parts.append(f"<p>Load at {last.isoformat()}: acute {status['acute']:.0f}, chronic {status['chronic']:.0f}, "
                 f"balance {status['balance']:+.0f}" + (f", acute:chronic {status['acwr']:.2f}" if status["acwr"] else "")
                 + f" (Banister TRIMP; max HR {_cell(limits.get('max_hr'))} from {html.escape(limits.get('max_source') or '-')})"
                 "</p>")
    if alerts:
        parts.append("<h2>Observations</h2><ul>" + "".join(f"<li>{html.escape(a['text'])}</li>" for a in alerts)
                     + f"</ul><p class='note'>{html.escape(analysis.ALERT_FOOTER)}</p>")
    style = ("body{font-family:system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#222}"
             "table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border:1px solid #ccd;padding:4px 6px;"
             "text-align:right}td:first-child,th:first-child{text-align:left}img{max-width:100%}.note{color:#555}")
    document = (f"<!doctype html><html><head><meta charset='utf-8'><title>Garmin report {first.isoformat()}</title>"
                f"<style>{style}</style></head><body>{''.join(parts)}</body></html>")
    target.write_text(document, encoding="utf-8")
    return target
