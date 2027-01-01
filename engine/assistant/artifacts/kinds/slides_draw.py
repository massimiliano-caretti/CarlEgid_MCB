"""
A slide's charts and shapes as HTML with inline SVG (slides_objects.py reads them): the same markup, to the character,
as assets/slides_objects.js draws in the page's editor (tested in node), so a slide looks the same in the page, its
editor, the presentation and the html / pdf / png exports. Coordinates are slide units (a slide is 1600 x 900), so
the drawing scales with the slide; colours are the theme's CSS variables (slides.css: --sl-accent, --sl-c2..6,
--sl-ink...), right in the light and the dark themes; every text goes in escaped.

  objects_html(objects)   <div class="sl-objects"> with a <figure class="sl-obj sl-chart"> (an SVG, role="img",
                          its data read out in aria-label, a <title> on each mark) or a <div class="sl-obj sl-shape">
                          (rect, rounded, ellipse: an SVG and its text, turned by rot about its middle) /
                          <div class="sl-obj sl-line"> (line, arrow) per object; "" for a slide without objects
A stacked column or bar chart puts each category's values one on the other (positives up from 0, negatives down);
stacked to 100% each value is its share of the category's total of absolute values, the ticks in %. A chart's axis
titles (x_title under the horizontal axis, y_title turned beside the vertical one) take room from its plot.
"""

from __future__ import annotations

import math
from html import escape

from engine.assistant.artifacts.kinds.slides_objects import LINES, number, num, on_colour

FONT_W, PAD, SERIES = 12, 12, 6          # a character's width at the tick font (22 units), the inner margin, colours
AXIS = 34                                # the room an axis title takes
PAINT_VARS = {"accent": "var(--sl-accent)", "ink": "var(--sl-ink)", "muted": "var(--sl-ink-2)",
              "surface": "var(--sl-surface)", "none": "none"}
TEXT_ON = {"accent": "var(--sl-on-accent)", "ink": "var(--sl-bg)", "muted": "var(--sl-bg)",
           "surface": "var(--sl-ink)", "none": "var(--sl-ink)"}


def _e(text) -> str:
    return escape(str(text), quote=True)


def _short(text: str, size: int) -> str:
    return text if len(text) <= size else text[:size - 1] + "…"


def _k(index: int) -> str:
    return f"sl-k{index % SERIES + 1}"


def _text(x: float, y: float, value: str, anchor: str, css: str) -> str:
    return f'<text class="{css}" x="{num(x)}" y="{num(y)}" text-anchor="{anchor}">{_e(value)}</text>'


def _r10(value: float) -> float:
    return math.floor(value * 1e10 + 0.5) / 1e10


def ticks(low: float, high: float) -> list[float]:
    """About five round values from low to high (dashboard_svg.nice_ticks, rounded the page's way)."""
    if low == high:
        low, high = (low - 1, high + 1) if low else (0.0, 1.0)
    step = (high - low) / 5
    power = 10 ** math.floor(math.log10(step))
    step = next(power * factor for factor in (1, 2, 2.5, 5, 10) if power * factor >= step)
    value, out = math.floor(low / step) * step, []
    while value <= high + step * 1e-9:
        out.append(_r10(value))
        value += step
    if out[-1] < high:
        out.append(_r10(value))
    return out


def tick_text(value: float) -> str:
    size = abs(value)
    for limit, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if size >= limit:
            return _decimals(value / limit) + suffix
    return _decimals(value)


def _decimals(value: float) -> str:
    text = "%.2f" % (math.floor(value * 100 + 0.5) / 100)
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return "0" if text in ("-0", "") else text


def _legend(entries: list[tuple[str, int]], width: float, height: float) -> tuple[list[str], float]:
    placed, x, row = [], float(PAD), 0
    for name, index in entries:
        label = _short(name, 20)
        size = 30 + len(label) * FONT_W + 18
        if x > PAD and x + size > width - PAD:
            row, x = row + 1, float(PAD)
        placed.append((x, row, label, index))
        x += size
    rows = row + 1 if entries else 0
    parts = []
    for x, row, label, index in placed:
        middle = height - PAD - (rows - row) * 32 + 16
        parts.append(f'<rect class="lg {_k(index)}" x="{num(x)}" y="{num(middle - 9)}" width="18" height="18" rx="4"/>')
        parts.append(_text(x + 26, middle + 8, label, "start", "t"))
    return parts, rows * 32


def _domain(series: list[list[float | None]], zero: bool) -> list[float]:
    values = [value for values in series for value in values if value is not None]
    low, high = (min(values), max(values)) if values else (0.0, 1.0)
    if zero:
        low, high = min(low, 0.0), max(high, 0.0)
    return ticks(low, high)


def _tip(name: str, category: str, raw: str) -> str:
    return f"<title>{_e(name)} · {_e(category)}: {_e(raw)}</title>"


def _stacks(series: list[list[float | None]], percent: bool) -> list[list[tuple[float, float] | None]]:
    """Each value's (start, end) on the value axis, stacked per category (positives up from 0, negatives down); to
    100% a value is its share of the category's total of absolute values."""
    spans: list[list[tuple[float, float] | None]] = [[None] * len(values) for values in series]
    for at in range(len(series[0]) if series else 0):
        total = 0.0
        for values in series:
            if values[at] is not None:
                total += abs(values[at])
        up, down = 0.0, 0.0
        for s, values in enumerate(series):
            value = values[at]
            if value is None:
                continue
            if percent:
                value = value / total * 100 if total else 0.0
            if value >= 0:
                spans[s][at], up = (up, up + value), up + value
            else:
                spans[s][at], down = (down + value, down), down + value
    return spans


def _scale(item: dict, series: list[list[float | None]], zero: bool):
    """(the ticks, each value's (start, end) or None, the tick text): stacked or side by side."""
    stacked = item.get("stacked", "")
    if not stacked:
        spans = [[None if value is None else (0.0, value) for value in values] for values in series]
        return _domain(series, zero), spans, tick_text
    spans = _stacks(series, stacked == "percent")
    marks = _domain([[end for span in values if span is not None for end in span] for values in spans], True)
    return marks, spans, (lambda value: tick_text(value) + "%") if stacked == "percent" else tick_text


def _raw(item: dict, rows: list[list[str]], s: int, at: int, spans) -> str:
    """A mark's value as written; stacked to 100% with its share."""
    raw = rows[at][s + 1]
    if item.get("stacked") == "percent":
        start, end = spans[s][at]
        share = end - start if start >= 0 else start - end         # a negative value's span lies under 0
        return f"{raw} ({math.floor(share + .5)}%)"
    return raw


def _axis_titles(item: dict, x0: float, x1: float, y0: float, y1: float) -> list[str]:
    """x_title under the horizontal axis's ticks, y_title turned beside the vertical one."""
    parts = []
    if item.get("x_title"):
        parts.append(_text((x0 + x1) / 2, y1 + 28 + 30, item["x_title"], "middle", "at"))
    if item.get("y_title"):
        x, y = PAD + 22, (y0 + y1) / 2
        parts.append(f'<text class="at" x="{num(x)}" y="{num(y)}" text-anchor="middle" '
                     f'transform="rotate(-90 {num(x)} {num(y)})">{_e(item["y_title"])}</text>')
    return parts


def _columns(kind: str, item: dict, top: float, bottom: float, width: float) -> list[str]:
    header, rows = item["data"][0], item["data"][1:]
    names, categories = header[1:], [row[0] for row in rows]
    series = [[number(row[s + 1]) for row in rows] for s in range(len(names))]
    marks, spans, label = _scale(item, series, kind == "column")
    low, high = marks[0], marks[-1]
    x0 = PAD + (AXIS if item.get("y_title") else 0) + max(len(label(mark)) for mark in marks) * FONT_W + 14
    x1, y0 = width - PAD, top + 8
    y1 = max(bottom - 34 - (AXIS if item.get("x_title") else 0), y0 + 20)

    def y(value: float) -> float:
        return y1 - (value - low) / ((high - low) or 1) * (y1 - y0)
    parts = []
    for mark in marks:
        parts.append(f'<line class="g" x1="{num(x0)}" x2="{num(x1)}" y1="{num(y(mark))}" y2="{num(y(mark))}"/>')
        parts.append(_text(x0 - 8, y(mark) + 7, label(mark), "end", "t"))
    parts += _axis_titles(item, x0, x1, y0, y1)
    count = len(categories)
    band = (x1 - x0) / max(count, 1)
    every = math.ceil(count / max(1, math.floor((x1 - x0) / 90))) if count else 1
    for at, name in enumerate(categories):
        if at % every == 0:
            parts.append(_text(x0 + band * (at + .5), y1 + 28, _short(name, 12), "middle", "t"))
    base = y(0) if low <= 0 <= high else y1
    many = len(series)
    stacked = bool(item.get("stacked"))
    for s, values in enumerate(series):
        if kind == "column":
            each = band * .76 / (1 if stacked else max(many, 1))
            for at, value in enumerate(values):
                if value is None:
                    continue
                left = x0 + band * at + band * .12 + (0 if stacked else s * each)
                start, end = (y(spans[s][at][0]), y(spans[s][at][1])) if stacked else (base, y(value))
                parts.append(f'<rect class="b {_k(s)}" x="{num(left)}" y="{num(min(start, end))}" '
                             f'width="{num(max(1, each - (2 if many > 1 and not stacked else 0)))}" '
                             f'height="{num(abs(end - start))}">'
                             f"{_tip(names[s], categories[at], _raw(item, rows, s, at, spans))}</rect>")
            continue
        points = [(x0 + band * (at + .5), y(value), at) for at, value in enumerate(values) if value is not None]
        if len(points) > 1:
            path = " ".join(f"{num(px)},{num(py)}" for px, py, _ in points)
            parts.append(f'<polyline class="ln {_k(s)}" points="{path}"/>')
        parts += [f'<circle class="dt {_k(s)}" cx="{num(px)}" cy="{num(py)}" r="6">'
                  f"{_tip(names[s], categories[at], rows[at][s + 1])}</circle>" for px, py, at in points]
    parts.append(f'<line class="ax" x1="{num(x0)}" x2="{num(x1)}" y1="{num(base)}" y2="{num(base)}"/>')
    return parts


def _bars(item: dict, top: float, bottom: float, width: float) -> list[str]:
    header, rows = item["data"][0], item["data"][1:]
    names, categories = header[1:], [row[0] for row in rows]
    series = [[number(row[s + 1]) for row in rows] for s in range(len(names))]
    marks, spans, label = _scale(item, series, True)
    low, high = marks[0], marks[-1]
    longest = max((len(_short(name, 16)) for name in categories), default=1)
    x0 = PAD + (AXIS if item.get("y_title") else 0) + min(width * .35, longest * FONT_W + 16)
    x1, y0 = width - PAD - 8, top + 4
    y1 = max(bottom - 34 - (AXIS if item.get("x_title") else 0), y0 + 20)

    def x(value: float) -> float:
        return x0 + (value - low) / ((high - low) or 1) * (x1 - x0)
    parts = []
    for mark in marks:
        parts.append(f'<line class="g" x1="{num(x(mark))}" x2="{num(x(mark))}" y1="{num(y0)}" y2="{num(y1)}"/>')
        parts.append(_text(x(mark), y1 + 28, label(mark), "middle", "t"))
    parts += _axis_titles(item, x0, x1, y0, y1)
    band = (y1 - y0) / max(len(categories), 1)
    for at, name in enumerate(categories):
        parts.append(_text(x0 - 10, y0 + band * (at + .5) + 8, _short(name, 16), "end", "t"))
    base = x(0) if low <= 0 <= high else x0
    many = len(series)
    stacked = bool(item.get("stacked"))
    each = band * .76 / (1 if stacked else max(many, 1))
    for s, values in enumerate(series):
        for at, value in enumerate(values):
            if value is None:
                continue
            start, end = (x(spans[s][at][0]), x(spans[s][at][1])) if stacked else (base, x(value))
            top_y = y0 + band * at + band * .12 + (0 if stacked else s * each)
            parts.append(f'<rect class="b {_k(s)}" x="{num(min(start, end))}" y="{num(top_y)}" '
                         f'width="{num(abs(end - start))}" height="{num(max(1, each - (2 if many > 1 and not stacked else 0)))}">'
                         f"{_tip(names[s], categories[at], _raw(item, rows, s, at, spans))}</rect>")
    parts.append(f'<line class="ax" x1="{num(base)}" x2="{num(base)}" y1="{num(y0)}" y2="{num(y1)}"/>')
    return parts


def _pie(item: dict, top: float, bottom: float, width: float) -> list[str]:
    rows = item["data"][1:]
    slices = [(at, value) for at, value in enumerate(number(row[1]) if len(row) > 1 else None for row in rows)
              if value is not None and value > 0]
    total = 0.0
    for _, value in slices:
        total += value
    cx, cy = width / 2, (top + bottom) / 2
    radius = max(8, min(width - 2 * PAD, bottom - top) / 2 - 4)
    inner = radius * .58 if item["chart"] == "donut" else 0
    parts, angle = [], -math.pi / 2

    def at_angle(r: float, a: float) -> str:
        return f"{num(cx + r * math.cos(a))},{num(cy + r * math.sin(a))}"
    for at, value in slices:
        tip = f"<title>{_e(rows[at][0])}: {_e(rows[at][1])} ({math.floor(value / total * 100 + .5)}%)</title>"
        if len(slices) == 1:
            ring = (f"M{num(cx - radius)},{num(cy)}a{num(radius)},{num(radius)} 0 1 0 {num(2 * radius)},0"
                    f"a{num(radius)},{num(radius)} 0 1 0 {num(-2 * radius)},0Z")
            if inner:
                ring += (f"M{num(cx - inner)},{num(cy)}a{num(inner)},{num(inner)} 0 1 0 {num(2 * inner)},0"
                         f"a{num(inner)},{num(inner)} 0 1 0 {num(-2 * inner)},0Z")
            parts.append(f'<path class="pc {_k(at)}" fill-rule="evenodd" d="{ring}">{tip}</path>')
            break
        sweep = value / total * 2 * math.pi
        start, angle = angle, angle + sweep
        large = 1 if sweep > math.pi else 0
        if inner:
            path = (f"M{at_angle(radius, start)}A{num(radius)},{num(radius)} 0 {large} 1 {at_angle(radius, angle)}"
                    f"L{at_angle(inner, angle)}A{num(inner)},{num(inner)} 0 {large} 0 {at_angle(inner, start)}Z")
        else:
            path = f"M{num(cx)},{num(cy)}L{at_angle(radius, start)}A{num(radius)},{num(radius)} 0 {large} 1 {at_angle(radius, angle)}Z"
        parts.append(f'<path class="pc {_k(at)}" d="{path}">{tip}</path>')
    return parts


def _summary(item: dict) -> str:
    """The chart read out (its aria-label): the title, then each category with its values, no word of a language."""
    header, rows = (item["data"][0], item["data"][1:]) if item["data"] else ([], [])
    said = "; ".join(f"{row[0]}: " + ", ".join(f"{name} {row[s + 1]}".strip() for s, name in enumerate(header[1:]))
                     for row in rows)
    return ". ".join(part for part in (item["title"], said) if part)


def chart_svg(item: dict) -> str:
    width, height = num(item["w"] * 16), num(item["h"] * 9)
    wide, high = float(width), float(height)
    parts, top = [], float(PAD)
    if item["title"]:
        parts.append(_text(wide / 2, PAD + 24, item["title"], "middle", "ct"))
        top = PAD + 40.0
    data = item["data"]
    pie = item["chart"] in ("pie", "donut")
    rows = data[1:]
    if pie:
        entries = [(row[0], at) for at, row in enumerate(rows) if len(row) > 1 and (number(row[1]) or 0) > 0]
    else:
        entries = [(name, at) for at, name in enumerate(data[0][1:])] if data and len(data[0]) > 2 else []
    legend, room = _legend(entries, wide, high)
    bottom = high - PAD - room
    if data and len(data[0]) > 1 and rows:
        draw = _pie(item, top, bottom, wide) if pie else _bars(item, top, bottom, wide) if item["chart"] == "bar" \
            else _columns(item["chart"], item, top, bottom, wide)
        parts += draw + legend
    return (f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{_e(_summary(item))}">'
            f'{"".join(parts)}</svg>')


def _place(item: dict) -> str:
    return f"left:{num(item['x'])}%;top:{num(item['y'])}%;width:{num(item['w'])}%;height:{num(item['h'])}%"


def _paint(value: str) -> str:
    return PAINT_VARS.get(value, value)


def shape_html(item: dict) -> str:
    kind, stroke = item["shape"], _paint(item["stroke"])
    if kind in LINES:
        x1, y1 = item["x"] * 16, item["y"] * 9
        x2, y2 = (item["x"] + item["w"]) * 16, (item["y"] + item["h"]) * 9
        dx, dy = x2 - x1, y2 - y1
        length = math.sqrt(dx * dx + dy * dy)
        head, end_x, end_y = "", x2, y2
        if kind == "arrow" and length > 0:
            ux, uy = dx / length, dy / length
            size = min(26, length / 2)
            end_x, end_y = x2 - ux * size, y2 - uy * size
            half = size * .5
            head = (f'<polygon points="{num(x2)},{num(y2)} {num(end_x - uy * half)},{num(end_y + ux * half)} '
                    f'{num(end_x + uy * half)},{num(end_y - ux * half)}"/>')
        return (f'<div class="sl-obj sl-line" data-obj="{kind}" style="--s:{stroke}">'
                f'<svg viewBox="0 0 1600 900" aria-hidden="true"><line x1="{num(x1)}" y1="{num(y1)}" '
                f'x2="{num(end_x)}" y2="{num(end_y)}"/>{head}</svg></div>')
    width, height = float(num(item["w"] * 16)), float(num(item["h"] * 9))
    turned = f";transform:rotate({num(item['rot'])}deg)" if item.get("rot") else ""
    fill = item["fill"]
    ink = TEXT_ON.get(fill) or on_colour(fill)
    if kind == "ellipse":
        drawn = (f'<ellipse cx="{num(width / 2)}" cy="{num(height / 2)}" rx="{num(max(0, width / 2 - 2))}" '
                 f'ry="{num(max(0, height / 2 - 2))}"/>')
    else:
        corner = f' rx="{num(min(width, height) * .18)}"' if kind == "rounded" else ""
        drawn = (f'<rect x="2" y="2" width="{num(max(0, width - 4))}" height="{num(max(0, height - 4))}"'
                 f"{corner}/>")
    text = f'<span class="sl-shape-text">{_e(item["text"])}</span>' if item["text"] else ""
    return (f'<div class="sl-obj sl-shape" data-obj="{kind}" style="{_place(item)};--f:{_paint(fill)};--s:{stroke};'
            f'--t:{ink}{turned}"><svg viewBox="0 0 {num(width)} {num(height)}" preserveAspectRatio="none" aria-hidden="true">'
            f"{drawn}</svg>{text}</div>")


def object_html(item: dict) -> str:
    if "chart" in item:
        return (f'<figure class="sl-obj sl-chart" data-obj="{item["chart"]}" style="{_place(item)}">'
                f"{chart_svg(item)}</figure>")
    return shape_html(item)


def objects_html(objects: list[dict]) -> str:
    """The slide's objects; one that comes in by a click (build) carries data-build (slides_motion.py)."""
    drawn = [object_html(item).replace(' class="sl-obj ', f' data-build="{item["build"]}" class="sl-obj ', 1)
             if item.get("build") else object_html(item) for item in objects]
    return f'<div class="sl-objects">{"".join(drawn)}</div>' if objects else ""
