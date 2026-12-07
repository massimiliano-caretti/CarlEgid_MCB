"""
The Prometheus text exposition format 0.0.4 of the turn metrics (GET /metrics, telemetry.prometheus; written by hand,
no client library). Pure: the metric store and the gauges in, the text out.

    render(store, gauges)       the body: every metric once with its # HELP and # TYPE lines; histograms as
                                <name>_bucket{le=...} (cumulative, ending at +Inf), <name>_sum, <name>_count; the
                                OTLP sums as counters <name>_total; the gauges as they are
    metric_name(name, unit, counter)
                                the OpenTelemetry name as Prometheus writes it: dots to underscores, the unit as a
                                suffix (s -> _seconds, x/s -> _per_second, {annotations} dropped), _total for counters
    CONTENT_TYPE                text/plain; version=0.0.4; charset=utf-8
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable

from engine.core.telemetry.metric_store import DESCRIPTIONS, MetricStore

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

_INVALID_NAME = re.compile(r"[^a-zA-Z0-9_:]")
_INVALID_LABEL = re.compile(r"[^a-zA-Z0-9_]")
_UNITS = {"s": "seconds", "ms": "milliseconds", "By": "bytes", "1": ""}


@dataclass(frozen=True)
class Gauge:
    name: str                             # already a Prometheus name (carlegid_..._...)
    help: str
    value: float


# --------------------------------------------------------------------------- #
# Names, labels, numbers
# --------------------------------------------------------------------------- #

def _unit_suffix(unit: str) -> str:
    unit = re.sub(r"\{[^}]*\}", "", unit or "").strip()
    if not unit:
        return ""
    if "/" in unit:
        top, _, bottom = unit.partition("/")
        per = {"s": "second", "m": "minute", "h": "hour"}.get(bottom, bottom)
        return "_".join(part for part in (_UNITS.get(top, top), "per", per) if part)
    return _UNITS.get(unit, unit)


def metric_name(name: str, unit: str = "", counter: bool = False) -> str:
    text = _INVALID_NAME.sub("_", name)
    if text[:1].isdigit():
        text = "_" + text
    suffix = _INVALID_NAME.sub("_", _unit_suffix(unit))
    if suffix and not text.endswith("_" + suffix):
        text += "_" + suffix
    if counter and not text.endswith("_total"):
        text += "_total"
    return text


def label_name(key: str) -> str:
    text = _INVALID_LABEL.sub("_", str(key))
    if not text or text[:1].isdigit():
        text = "_" + text
    return "_" + text if text.startswith("__") else text      # __ is reserved for Prometheus itself


def escape_label_value(value: Any) -> str:
    """Backslash, double quote and line feed escaped (the 0.0.4 rules); booleans as true / false."""
    text = ("true" if value else "false") if isinstance(value, bool) else str(value)
    return text.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n")


def escape_help(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("\n", "\\n")


def number(value: float) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)


def labels(pairs: Iterable[tuple[str, Any]], extra: tuple[str, str] | None = None) -> str:
    items = [f'{label_name(k)}="{escape_label_value(v)}"' for k, v in pairs]
    if extra is not None:
        items.append(f'{extra[0]}="{extra[1]}"')
    return "{" + ",".join(items) + "}" if items else ""


# --------------------------------------------------------------------------- #
# The body
# --------------------------------------------------------------------------- #

def _header(lines: list[str], name: str, kind: str, description: str) -> None:
    lines.append(f"# HELP {name} {escape_help(description)}")
    lines.append(f"# TYPE {name} {kind}")


def render(store: MetricStore | None, gauges: Iterable[Gauge] = ()) -> str:
    """The exposition text (ends with a line feed). Each metric family appears once, its series sorted."""
    lines: list[str] = []
    histograms: dict[str, list] = {}
    counters: dict[str, list] = {}
    if store is not None:
        for (name, pairs), state in list(store.histograms.items()):
            histograms.setdefault(name, []).append((pairs, state))
        for (name, pairs), value in list(store.sums.items()):
            counters.setdefault(name, []).append((pairs, value))
    for name in sorted(histograms):
        unit, description = DESCRIPTIONS.get(name, ("", ""))
        family = metric_name(name, unit)
        _header(lines, family, "histogram", description or name)
        for pairs, state in sorted(histograms[name], key=lambda item: repr(item[0])):
            running = 0
            for bound, hits in zip(state.bounds, state.buckets or [0] * (len(state.bounds) + 1)):
                running += hits
                lines.append(f"{family}_bucket{labels(pairs, ('le', number(float(bound))))} {running}")
            lines.append(f"{family}_bucket{labels(pairs, ('le', '+Inf'))} {state.count}")
            lines.append(f"{family}_sum{labels(pairs)} {number(float(state.total))}")
            lines.append(f"{family}_count{labels(pairs)} {state.count}")
    for name in sorted(counters):
        unit, description = DESCRIPTIONS.get(name, ("", ""))
        family = metric_name(name, unit, counter=True)
        _header(lines, family, "counter", description or name)
        for pairs, value in sorted(counters[name], key=lambda item: repr(item[0])):
            lines.append(f"{family}{labels(pairs)} {number(value)}")
    for gauge in sorted(gauges, key=lambda g: g.name):
        _header(lines, gauge.name, "gauge", gauge.help)
        lines.append(f"{gauge.name} {number(gauge.value)}")
    return "\n".join(lines) + "\n" if lines else ""


__all__ = ["CONTENT_TYPE", "Gauge", "escape_help", "escape_label_value", "label_name", "labels", "metric_name",
           "number", "render"]
