"""
CarlEgid's own chart component, server side: rows + a chart spec as an inline SVG (no script, no network).
assets/dashboard.js draws the same marks in the page when a db collection updates a chart.

  chart_figure(spec, rows)   <figure>: the title, the SVG (bar, stacked bar, line, area, scatter with its trend
                             line, pie), a KPI tile or a table, a legend for two or more series, a native tooltip
                             (<title>) on every mark, the data as a table and where the data come from (Source);
                             the axis titles of "x_title" / "y_title" (bar, line, area, scatter) left of the y ticks
                             and under the x labels (the viewBox grows by AXIS_ROOM for each)
A wide chart is drawn on a wider canvas (WIDE_WIDTH), so its labels keep their size on a wide window; the page script
draws every chart again at the width it really has.
Marks follow one style: series colours in fixed order (--s1..--s8, a 9th pie slice folds into "Other"), 2px lines,
rounded bar ends on the value side, a 2px surface gap between fills, a recessive grid and a single y axis.
"""

from __future__ import annotations

import math
from html import escape

import json

from engine.assistant.artifacts.kinds.dashboard_data import aggregate, as_list, kpi_value, number
from engine.assistant.artifacts.kinds.theme import SERIES

WIDTH, WIDE_WIDTH, HEIGHT = 640, 1240, 320
LEFT, RIGHT, TOP, BOTTOM = 56, 16, 16, 44
TABLE_ROWS = 200


def fmt(value: float) -> str:
    size = abs(value)
    for limit, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if size >= limit:
            return f"{value / limit:.3g}{suffix}"
    return f"{value:.4g}" if value != int(value) else str(int(value))


def nice_ticks(low: float, high: float, count: int = 5) -> list[float]:
    if low == high:
        low, high = (low - 1, high + 1) if low else (0.0, 1.0)
    step = (high - low) / max(count, 1)
    power = 10 ** math.floor(math.log10(step))
    step = next(power * factor for factor in (1, 2, 2.5, 5, 10) if power * factor >= step)
    start = math.floor(low / step) * step
    ticks, value = [], start
    while value <= high + step * 1e-9:
        ticks.append(round(value, 10))
        value += step
    if ticks[-1] < high:
        ticks.append(round(value, 10))
    return ticks


def _a(text) -> str:
    return escape(str(text), quote=True)


def _short(text: str, size: int = 14) -> str:
    return text if len(text) <= size else text[:size - 1] + "…"


def _scale(low: float, high: float, out_low: float, out_high: float):
    span = (high - low) or 1.0
    return lambda value: out_low + (value - low) / span * (out_high - out_low)


def cell(value) -> str:
    """A table cell: a whole number without ".0", other numbers with up to 12 significant digits."""
    if isinstance(value, bool) or value is None:
        return "" if value is None else str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.12g}"
    return str(value)


def _y_axis(ticks: list[float], y, width: int = WIDTH) -> list[str]:
    parts = []
    for tick in ticks:
        pos = y(tick)
        parts.append(f'<line class="gridline" x1="{LEFT}" x2="{width - RIGHT}" y1="{pos:.1f}" y2="{pos:.1f}"/>')
        parts.append(f'<text class="tick" x="{LEFT - 6}" y="{pos + 4:.1f}" text-anchor="end">{escape(fmt(tick))}</text>')
    return parts


def _x_labels(labels: list[str], x, width: int = WIDTH) -> list[str]:
    every = max(1, math.ceil(len(labels) / max(4, (width - LEFT - RIGHT) // 64)))
    return [f'<text class="tick" x="{x(i):.1f}" y="{HEIGHT - BOTTOM + 18}" text-anchor="middle">'
            f"<title>{escape(label)}</title>{escape(_short(label))}</text>"
            for i, label in enumerate(labels) if i % every == 0]


def _bar_path(x0: float, width: float, y0: float, y1: float) -> str:
    """A bar from the baseline y0 to the value y1, its value end rounded (4px or less)."""
    radius = min(4.0, width / 2, abs(y1 - y0))
    up = y1 < y0
    edge = y1 + radius if up else y1 - radius
    sweep = 1 if up else 0
    return (f"M{x0:.1f},{y0:.1f}V{edge:.1f}A{radius:.1f},{radius:.1f} 0 0 {sweep} {x0 + radius:.1f},{y1:.1f}"
            f"H{x0 + width - radius:.1f}A{radius:.1f},{radius:.1f} 0 0 {sweep} {x0 + width:.1f},{edge:.1f}"
            f"V{y0:.1f}Z")


def _values(rows: list[dict], column: str) -> list[float | None]:
    return [number(row.get(column)) for row in rows]


def _domain(series: list[list[float | None]], zero: bool) -> tuple[float, float]:
    values = [value for values in series for value in values if value is not None]
    low, high = (min(values), max(values)) if values else (0.0, 1.0)
    if zero:
        low, high = min(low, 0.0), max(high, 0.0)
    return low, high


def _stacks(series: list[list[float | None]]) -> list[list[tuple[float, float] | None]]:
    """Each value of each series as (from, to) on its category's stack (negatives stacked downwards)."""
    count = max((len(values) for values in series), default=0)
    up, down = [0.0] * count, [0.0] * count
    out = []
    for values in series:
        spans: list[tuple[float, float] | None] = []
        for i, value in enumerate(values):
            if value is None:
                spans.append(None)
                continue
            base = up if value >= 0 else down
            spans.append((base[i], base[i] + value))
            base[i] += value
        out.append(spans)
    return out


def _bar_or_line(kind: str, rows: list[dict], x_column: str, ys: list[str], stacked: bool = False,
                 width: int = WIDTH) -> list[str]:
    labels = [str(row.get(x_column, "")) for row in rows] if x_column else [str(i + 1) for i in range(len(rows))]
    series = [_values(rows, column) for column in ys]
    stacks = _stacks(series) if stacked and kind == "bar" else None
    extent = [[end for span in spans if span for end in span] for spans in stacks] if stacks else series
    ticks = nice_ticks(*_domain(extent, zero=kind in ("bar", "area")))
    y = _scale(ticks[0], ticks[-1], HEIGHT - BOTTOM, TOP)
    plot = width - LEFT - RIGHT
    count = max(len(labels), 1)
    if kind == "bar":
        band = plot / count
        x = lambda i: LEFT + band * (i + 0.5)                                       # noqa: E731
    else:
        x = lambda i: LEFT + (plot * i / (count - 1) if count > 1 else plot / 2)   # noqa: E731
    parts = _y_axis(ticks, y, width) + _x_labels(labels, x, width)
    base = y(0.0) if ticks[0] <= 0 <= ticks[-1] else HEIGHT - BOTTOM
    for s, (column, values) in enumerate(zip(ys, series)):
        css = f"series-{s % SERIES + 1}"
        if kind == "bar":
            inner = band * 0.8
            each = inner if stacks else max(inner / len(ys) - 2, 1.0)
            for i, value in enumerate(values):
                if value is None:
                    continue
                left = x(i) - inner / 2 + (0 if stacks else s * (each + 2))
                low, high = stacks[s][i] if stacks else (0.0, value)
                path = _bar_path(left, each, y(low) if stacks else base, y(high))
                parts.append(f'<path class="bar {css}" d="{path}"><title>{escape(column)} · {escape(labels[i])}: '
                             f"{escape(fmt(value))}</title></path>")
            continue
        points = [(x(i), y(value), i, value) for i, value in enumerate(values) if value is not None]
        if points:
            path = "M" + "L".join(f"{px:.1f},{py:.1f}" for px, py, _, _ in points)
            if kind == "area":
                parts.append(f'<path class="area {css}" d="{path}L{points[-1][0]:.1f},{base:.1f}'
                             f'L{points[0][0]:.1f},{base:.1f}Z"/>')
            parts.append(f'<path class="line {css}" d="{path}"/>')
        parts += [f'<circle class="dot {css}" cx="{px:.1f}" cy="{py:.1f}" r="4"><title>{escape(column)} · '
                  f"{escape(labels[i])}: {escape(fmt(value))}</title></circle>" for px, py, i, value in points]
    parts.append(f'<line class="axis" x1="{LEFT}" x2="{width - RIGHT}" y1="{base:.1f}" y2="{base:.1f}"/>')
    return parts


def trend_line(xs: list[float | None], ys: list[float | None]) -> tuple[float, float] | None:
    """(slope, intercept) of the least-squares line through the points, None under two distinct x."""
    points = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
    if len(points) < 2:
        return None
    mean_x = sum(a for a, _ in points) / len(points)
    mean_y = sum(b for _, b in points) / len(points)
    spread = sum((a - mean_x) ** 2 for a, _ in points)
    if not spread:
        return None
    slope = sum((a - mean_x) * (b - mean_y) for a, b in points) / spread
    return slope, mean_y - slope * mean_x


def clipped(line: tuple[float, float], xs: tuple[float, float], ys: tuple[float, float]):
    """The two ends of y = slope * x + intercept inside the box xs x ys (None when it misses the box)."""
    slope, intercept = line
    low, high = xs
    if slope:
        low = max(low, min((ys[0] - intercept) / slope, (ys[1] - intercept) / slope))
        high = min(high, max((ys[0] - intercept) / slope, (ys[1] - intercept) / slope))
    elif not ys[0] <= intercept <= ys[1]:
        return None
    if low > high:
        return None
    return (low, slope * low + intercept), (high, slope * high + intercept)


def _scatter(rows: list[dict], x_column: str, ys: list[str], trend: bool = False, width: int = WIDTH) -> list[str]:
    xs = _values(rows, x_column)
    series = [_values(rows, column) for column in ys]
    x_ticks = nice_ticks(*_domain([xs], zero=False))
    y_ticks = nice_ticks(*_domain(series, zero=False))
    x = _scale(x_ticks[0], x_ticks[-1], LEFT, width - RIGHT)
    y = _scale(y_ticks[0], y_ticks[-1], HEIGHT - BOTTOM, TOP)
    parts = _y_axis(y_ticks, y, width)
    parts += [f'<text class="tick" x="{x(tick):.1f}" y="{HEIGHT - BOTTOM + 18}" text-anchor="middle">'
              f"{escape(fmt(tick))}</text>" for tick in x_ticks]
    many = len(ys) > SERIES                    # past the 7th series: slot 8, one legend entry "Other"
    for s, (column, values) in enumerate(zip(ys, series)):
        css = f"series-{min(s, SERIES - 1) + 1 if many else s % SERIES + 1}"
        parts += [f'<circle class="dot {css}" cx="{x(px):.1f}" cy="{y(py):.1f}" r="4"><title>{escape(column)}: '
                  f"{escape(x_column)} {escape(fmt(px))}, {escape(fmt(py))}</title></circle>"
                  for px, py in zip(xs, values) if px is not None and py is not None]
        line = trend_line(xs, values) if trend else None
        ends = clipped(line, (x_ticks[0], x_ticks[-1]), (y_ticks[0], y_ticks[-1])) if line else None
        if ends:
            (ax, ay), (bx, by) = ends
            parts.append(f'<line class="trend {css}" x1="{x(ax):.1f}" y1="{y(ay):.1f}" x2="{x(bx):.1f}" '
                         f'y2="{y(by):.1f}"><title>{escape(column)}: trend</title></line>')
    return parts


def pie_slices(rows: list[dict], label_column: str, value_column: str) -> list[tuple[str, float]]:
    slices = [(str(row.get(label_column, "")), number(row.get(value_column)) or 0.0) for row in rows]
    slices = sorted((item for item in slices if item[1] > 0), key=lambda item: -item[1])
    if len(slices) > SERIES:
        slices = slices[:SERIES - 1] + [("Other", sum(value for _, value in slices[SERIES - 1:]))]
    return slices


def _pie(slices: list[tuple[str, float]], width: int = WIDTH) -> list[str]:
    total = sum(value for _, value in slices) or 1.0
    cx, cy, radius = width / 2, HEIGHT / 2, HEIGHT / 2 - 16
    parts, angle = [], -math.pi / 2
    for s, (label, value) in enumerate(slices):
        sweep = value / total * 2 * math.pi
        tip = f"<title>{escape(label)}: {escape(fmt(value))} ({value / total:.0%})</title>"
        if len(slices) == 1:
            parts.append(f'<circle class="slice series-1" cx="{cx}" cy="{cy}" r="{radius}">{tip}</circle>')
            break
        x0, y0 = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        angle += sweep
        x1, y1 = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        large = 1 if sweep > math.pi else 0
        parts.append(f'<path class="slice series-{s + 1}" d="M{cx},{cy}L{x0:.1f},{y0:.1f}'
                     f'A{radius},{radius} 0 {large} 1 {x1:.1f},{y1:.1f}Z">{tip}</path>')
    return parts


def data_table(rows: list[dict], columns: list[str] | None = None) -> str:
    columns = columns or list(dict.fromkeys(key for row in rows for key in row))
    head = "".join(f"<th>{escape(column)}</th>" for column in columns)
    body = "".join("<tr>" + "".join(f"<td>{escape(cell(row.get(column)))}</td>" for column in columns) + "</tr>"
                   for row in rows[:TABLE_ROWS])
    more = f'<p class="muted">{len(rows) - TABLE_ROWS} more rows not shown</p>' if len(rows) > TABLE_ROWS else ""
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{more}'


def _legend(names: list[str]) -> str:
    items = "".join(f'<li><span class="swatch series-{i % SERIES + 1}"></span>{escape(name)}</li>'
                    for i, name in enumerate(names))
    return f'<ul class="legend">{items}</ul>'


def chart_svg(spec: dict, rows: list[dict], width: int = WIDTH) -> tuple[str, list[str]]:
    """The SVG of a chart and the names of its series (the legend)."""
    kind, x_column = spec.get("type"), str(spec.get("x") or "")
    rows, ys = aggregate(rows, spec)
    if kind == "pie":
        slices = pie_slices(rows, x_column, ys[0] if ys else "")
        parts, names = _pie(slices, width), [f"{label} ({fmt(value)})" for label, value in slices]
    elif kind == "scatter":
        parts = _scatter(rows, x_column, ys, bool(spec.get("trend")), width)
        names = [*ys[:SERIES - 1], "Other"] if len(ys) > SERIES else ys
    else:
        parts, names = _bar_or_line(str(kind), rows, x_column, ys, bool(spec.get("stacked")), width), ys
    if not rows:
        parts.append(f'<text class="empty" x="{width / 2}" y="{HEIGHT / 2}" text-anchor="middle">No data yet</text>')
    x_title, y_title = axis_titles(spec) if kind in AXIS_KINDS else ("", "")
    left, below = (AXIS_ROOM if y_title else 0), (AXIS_ROOM if x_title else 0)
    if x_title:
        parts.append(f'<text class="axis-title" x="{LEFT + (width - LEFT - RIGHT) / 2:.1f}" y="{HEIGHT + 12}" '
                     f'text-anchor="middle">{escape(x_title)}</text>')
    if y_title:
        middle = TOP + (HEIGHT - TOP - BOTTOM) / 2
        parts.append(f'<text class="axis-title" x="{14 - AXIS_ROOM}" y="{middle:.1f}" text-anchor="middle" '
                     f'transform="rotate(-90 {14 - AXIS_ROOM} {middle:.1f})">{escape(y_title)}</text>')
    label = _a(spec.get("title") or f"{kind} chart")
    svg = (f'<svg class="chart-svg" viewBox="{-left} 0 {width + left} {HEIGHT + below}" role="img" '
           f'aria-label="{label}" preserveAspectRatio="xMidYMid meet">{"".join(parts)}</svg>')
    return svg, names


AXIS_KINDS = ("bar", "line", "area", "scatter")
AXIS_ROOM = 20                  # the room an axis title takes: left of the y ticks, under the x labels


def axis_titles(spec: dict) -> tuple[str, str]:
    """The chart's x and y axis titles ("x_title" / "y_title", or "x_label" / "y_label"), one line, at most 80."""
    def one(*keys) -> str:
        value = next((spec[key] for key in keys if isinstance(spec.get(key), str) and spec[key].strip()), "")
        return " ".join(value.split())[:80]
    return one("x_title", "x_label"), one("y_title", "y_label")


def kpi_body(spec: dict, rows: list[dict]) -> str:
    value, previous = kpi_value(rows, spec)
    shown = escape(fmt(value)) if value is not None else "–"
    delta = ""
    if value is not None and previous is not None and previous != value:
        up = value > previous
        change = f" ({(value - previous) / abs(previous):+.0%})" if previous else ""
        delta = (f'<span class="kpi-delta {"up" if up else "down"}"><span class="kpi-arrow">{"▲" if up else "▼"}'
                 f"</span> {escape(fmt(abs(value - previous)))}{escape(change)}</span>")
    unit = f'<span class="kpi-unit">{escape(str(spec["unit"]))}</span>' if spec.get("unit") else ""
    return f'<p class="kpi-value">{shown}{unit}</p>{delta}'


def chart_body(spec: dict, rows: list[dict], width: int = WIDTH) -> str:
    """The inside of a chart's figure (what the page script draws again)."""
    if spec.get("type") == "table":
        return data_table(rows, as_list(spec.get("columns")) or None)
    if spec.get("type") == "kpi":
        return kpi_body(spec, rows)
    svg, names = chart_svg(spec, rows, width)
    legend = _legend(names) if len(names) >= 2 or spec.get("type") == "pie" else ""
    shown, ys = aggregate(rows, spec)
    return (f"{svg}{legend}<details class=\"chart-data\"><summary data-t=\"Data\">Data</summary>"
            f"{data_table(shown, [c for c in [str(spec.get('x') or ''), *ys] if c] or None)}"
            f"</details>")


def where_from(spec: dict, sources: dict[str, dict]) -> str:
    """Where a chart's data come from, as one line: the file, the db collection or the connector query."""
    if spec.get("source") and str(spec["source"]) in sources:
        found = sources[str(spec["source"])]
        args = json.dumps(found["args"], ensure_ascii=False, separators=(", ", ": ")) if found["args"] else ""
        return f"{found['connector']} · {found['operation']}{(' ' + args) if args else ''}"
    if spec.get("collection"):
        return f"db · {spec['collection']}"
    return str(spec.get("data") or "")


def series_shape(spec: dict, rows: list[dict]) -> tuple[int, bool]:
    """(how many colours the chart draws, whether they close a ring: a pie's last slice touches its first)."""
    shown, ys = aggregate(rows, spec)
    if spec.get("type") == "pie":
        return max(1, len(pie_slices(shown, str(spec.get("x") or ""), ys[0] if ys else ""))), True
    return max(1, min(len(ys), SERIES)), False


def chart_figure(spec: dict, rows: list[dict], index: int, sources: dict[str, dict] | None = None,
                 colours: list[str] | None = None, note: str = "") -> str:
    """The chart's card; `colours`: checked colours for its series (charts/check.readable_palette), set as the
    card's own --s1..--s8 so the page script's redraws keep them; `note`: why given colours were replaced."""
    title = escape(str(spec.get("title") or ""))
    caption = f"<figcaption>{title}</figcaption>" if title else ""
    kind = spec.get("type")
    wide = " wide" if (spec.get("wide") or kind == "table") and kind != "kpi" else ""
    origin = where_from(spec, sources or {})
    extra = (f' {spec["agg"]}' if spec.get("agg") else "")
    source = (f'<details class="chart-source"><summary data-t="Source">Source</summary><code>{escape(origin)}'
              f"{escape(extra)}</code></details>") if origin else ""
    width = WIDE_WIDTH if wide else WIDTH
    style = (' style="' + ";".join(f"--s{slot}:{_a(value)}" for slot, value in enumerate(colours, 1)) + '"'
             if colours else "")
    return (f'<figure class="card chart{wide}{" kpi" if kind == "kpi" else ""}" data-chart="{index}"{style}>{caption}'
            f'<div class="chart-body">{chart_body(spec, rows, width)}</div>{note}{source}</figure>')
