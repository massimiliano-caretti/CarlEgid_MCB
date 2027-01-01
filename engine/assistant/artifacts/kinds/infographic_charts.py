"""
The infographic's drawn blocks (kinds/infographic.py): pie and donut charts, a line chart and pictograms, as inline SVG
written here with no script, so the page, its PNG / PDF pictures and its video show the same thing.

  pie(block, donut)   a ring of slices (one stroked circle each, pathLength 100: a 100% slice is a whole circle) beside
                      a legend with each part's share; at most 8 parts (infographic.share_items), the theme's series
                      colours; a donut shows the largest part's share in its middle
  line(block)         one series over its labels: axis ticks at round steps, the zero line when the values cross it,
                      the area under the line lightly filled; drawn twice, wide (640) and narrow (340, fewer labels),
                      and the page's CSS shows the one that fits, so the text stays readable on a phone
  pictogram(block, n) per item 'value' lit icons out of 'total' (a part of the last one lit for a fraction), the
                      number big beside them and the label under; ICONS drawn once as symbols (symbols(names))
  amount(value, unit) a value as text: thousands grouped, at most 2 decimals, '%' joined, other units after a space

Every chart is role="img" with an aria-label that says its values, and a <title>; colours come from the theme's CSS
variables (light and dark), set through classes and style properties (an SVG attribute cannot read var()).
"""

from __future__ import annotations

import math
from html import escape

SERIES = ("var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)", "var(--s7)", "var(--s8)")
ICON_PATHS = {
    "person": '<circle cx="12" cy="6.5" r="4.2"/><path d="M3.5 22c0-5.2 3.8-8.6 8.5-8.6s8.5 3.4 8.5 8.6z"/>',
    "drop": '<path d="M12 2.2C8.3 7.6 5 11.4 5 15.2a7 7 0 0 0 14 0c0-3.8-3.3-7.6-7-13z"/>',
    "leaf": '<path d="M20.5 3C10.2 3 4 8.2 4 15c0 1.9.5 3.4 1.3 4.6L3 22h2.6l1.5-1.5c1.4 1 3 1.5 4.9 1.5 6.3 0 '
            '8.5-7 8.5-19z"/>',
    "house": '<path d="M12 2.8 1.8 11.6h3V21h5.6v-6.2h3.2V21h5.6v-9.4h3z"/>',
    "car": '<path fill-rule="evenodd" d="M5 10.6l1.7-4.4A2 2 0 0 1 8.6 5h6.8a2 2 0 0 1 1.9 1.2l1.7 4.4A2 2 0 0 1 '
           '21 12.6V18h-2v2h-3.2v-2H8.2v2H5v-2H3v-5.4a2 2 0 0 1 2-2zm2.3-.2h9.4l-1.2-3.2a.8.8 0 0 0-.7-.5H9.2a.8.8 '
           '0 0 0-.7.5zM6.6 15.7a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3zm10.8 0a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z"/>',
    "heart": '<path d="M12 21.2S3.5 15.8 3.5 9.6A4.9 4.9 0 0 1 12 6.4a4.9 4.9 0 0 1 8.5 3.2c0 6.2-8.5 11.6-8.5 '
             '11.6z"/>',
    "star": '<path d="M12 2.4l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.2l-5.9 3.3 1.3-6.6-4.9-4.6 6.6-.8z"/>',
    "circle": '<circle cx="12" cy="12" r="9"/>',
}
CELL = 30                                  # an icon's place in a pictogram (the icon 24, the gap 6)
ICON_SCALE = 1.4                           # drawn at 34 px an icon on a wide screen
LINE_SIZES = {"wide": (640, 280, 13, 12, 8), "narrow": (340, 250, 12, 6, 5)}   # width, height, font, values, x labels


def amount(value: float, unit: str = "") -> str:
    shown = f"{value:,.2f}".rstrip("0").rstrip(".") if value % 1 else f"{value:,.0f}"
    return shown + (unit if unit in ("%", "‰") else f" {unit}" if unit else "")


def _percent(value: float, total: float) -> str:
    share = 100 * value / total if total else 0
    return f"{share:.1f}%" if 0 < share < 1 else f"{round(share)}%"


def pie(block: dict, items: list[dict], donut: bool = False) -> str:
    """The pie or donut of `items` (already cut to 8 parts by the caller)."""
    total = sum(item["value"] for item in items) or 1
    radius, width = (70, 40) if donut else (45, 90)          # the stroked circle's radius and stroke: 90 outer
    gap = 0.35 if len(items) > 1 else 0
    slices, start = [], 0.0
    for index, item in enumerate(items):
        share = 100 * item["value"] / total
        if share > 0:
            slices.append(f'<circle class="ig-slice" r="{radius}" pathLength="100" style="stroke:{SERIES[index]};'
                          f'stroke-width:{width}" stroke-dasharray="{max(share - gap, 0.1):.3f} 100" '
                          f'stroke-dashoffset="{-start:.3f}"><title>{escape(item["label"])}: '
                          f'{escape(amount(item["value"], block["unit"]))} ({_percent(item["value"], total)})</title>'
                          "</circle>")
        start += share
    said = ", ".join(f'{item["label"]}: {amount(item["value"], block["unit"])} ({_percent(item["value"], total)})'
                     for item in items)
    middle = ""
    if donut and items:
        top = max(items, key=lambda item: item["value"])
        name = top["label"] if len(top["label"]) <= 16 else top["label"][:15] + "…"
        middle = (f'<text class="ig-donut-n" y="4" text-anchor="middle">{_percent(top["value"], total)}</text>'
                  f'<text class="ig-donut-l" y="30" text-anchor="middle">{escape(name)}</text>')
    title = escape(block["title"] or said)
    svg = (f'<svg class="ig-pie-svg" viewBox="-100 -100 200 200" role="img" aria-label="{escape(said)}">'
           f'<title>{title}</title><g transform="rotate(-90)">{"".join(slices)}</g>{middle}</svg>')
    legend = "".join(f'<li><i style="--c:{SERIES[index]}"></i>{escape(item["label"])} '
                     f'<b>{_percent(item["value"], total)}</b>'
                     + (f' <small>{escape(amount(item["value"], block["unit"]))}</small>' if block["unit"] else "")
                     + "</li>" for index, item in enumerate(items))
    return f'<div class="ig-pie">{svg}<ul class="ig-legend ig-legend-list">{legend}</ul></div>'


def _ticks(low: float, high: float, count: int = 4) -> list[float]:
    """Round steps (1, 2, 2.5, 5 x 10^k) that cover low..high in about `count` intervals."""
    if high == low:
        high, low = high + (abs(high) or 1), low - (abs(low) or 1) * (1 if low < 0 else 0)
    raw = (high - low) / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(power * factor for factor in (1, 2, 2.5, 5, 10) if power * factor >= raw)
    first = math.floor(low / step) * step
    ticks = []
    value = first
    while value < high + step * 0.999 and len(ticks) < 12:
        ticks.append(round(value, 10))
        value += step
    return ticks


def _line_svg(block: dict, size: str) -> str:
    width, height, font, most_values, most_labels = LINE_SIZES[size]
    items = block["items"]
    values = [item["value"] for item in items]
    ticks = _ticks(min(min(values), 0), max(max(values), 0))
    low, high = ticks[0], ticks[-1]
    unit = block["unit"]
    left = 12 + font * 0.62 * max(len(amount(tick, unit if unit in ("%", "‰") else "")) for tick in ticks)
    right, top, bottom = 18, 26, 34
    span = max(len(items) - 1, 1)

    def x(index: int) -> float:
        return left + (width - left - right) * (index / span if len(items) > 1 else 0.5)

    def y(value: float) -> float:
        return top + (height - top - bottom) * (1 - (value - low) / ((high - low) or 1))

    grid = "".join(f'<line class="ig-grid{" ig-zero" if tick == 0 else ""}" x1="{left:.1f}" x2="{width - right}" '
                   f'y1="{y(tick):.1f}" y2="{y(tick):.1f}"/><text class="ig-tick" x="{left - 8:.1f}" '
                   f'y="{y(tick) + font * 0.35:.1f}" text-anchor="end">'
                   f'{escape(amount(tick, unit if unit in ("%", "‰") else ""))}</text>' for tick in ticks)
    points = [(x(index), y(item["value"])) for index, item in enumerate(items)]
    path = "M" + " L".join(f"{px:.1f} {py:.1f}" for px, py in points)
    base = y(min(max(0, low), high))
    area = f'{path} L{points[-1][0]:.1f} {base:.1f} L{points[0][0]:.1f} {base:.1f} Z'
    every = max(1, math.ceil(len(items) / most_labels))
    shown = list(range(0, len(items), every))
    if shown[-1] != len(items) - 1:                         # the last label always, the one before it if too close
        shown = shown[:-1] if len(items) - 1 - shown[-1] < every / 2 and len(shown) > 1 else shown
        shown.append(len(items) - 1)
    labels = "".join(f'<text class="ig-x" x="{x(index):.1f}" y="{height - 10}" text-anchor="middle">'
                     f'{escape(items[index]["label"][:14])}</text>' for index in shown)
    peak = values.index(max(values))
    marked = range(len(items)) if len(items) <= most_values else {0, peak, len(items) - 1}
    dots = "".join(f'<circle class="ig-dot" cx="{px:.1f}" cy="{py:.1f}" r="{4.5 if size == "wide" else 3.5}" '
                   f'style="--k:{index}"><title>{escape(items[index]["label"])}: '
                   f'{escape(amount(items[index]["value"], unit))}</title></circle>'
                   for index, (px, py) in enumerate(points))
    def anchor(index: int) -> str:                          # the ends' numbers kept off the axis and the edge
        if len(items) > 1 and index == 0:
            return f'x="{points[0][0] + 5:.1f}" text-anchor="start"'
        if len(items) > 1 and index == len(items) - 1:
            return f'x="{points[index][0] - 5:.1f}" text-anchor="end"'
        return f'x="{points[index][0]:.1f}" text-anchor="middle"'

    numbers = "".join(f'<text class="ig-v" {anchor(index)} y="{points[index][1] - 10:.1f}">{escape(amount(items[index]["value"], unit if unit in ("%", "‰") else ""))}'
                      "</text>" for index in sorted(marked))
    said = ", ".join(f'{item["label"]}: {amount(item["value"], unit)}' for item in items)
    return (f'<svg class="ig-line-svg ig-line-{size}" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{escape(said)}" style="font-size:{font}px"><title>{escape(block["title"] or said)}</title>'
            f'{grid}<path class="ig-area" d="{area}"/><path class="ig-path" d="{path}" pathLength="1"/>{dots}'
            f'{numbers}{labels}</svg>')


def line(block: dict) -> str:
    unit = block["unit"] if block["unit"] and block["unit"] not in ("%", "‰") else ""
    note = f'<p class="ig-unit">{escape(unit)}</p>' if unit else ""
    return f'<div class="ig-line">{note}{_line_svg(block, "wide")}{_line_svg(block, "narrow")}</div>'


def symbols(names: set[str]) -> str:
    """The icons the pictograms use, drawn once (a hidden SVG with one <symbol> each)."""
    if not names:
        return ""
    defs = "".join(f'<symbol id="ig-icon-{name}" viewBox="0 0 24 24">{ICON_PATHS[name]}</symbol>'
                   for name in sorted(names))
    return f'<svg class="ig-symbols" width="0" height="0" aria-hidden="true" focusable="false"><defs>{defs}</defs></svg>'


def pictogram(block: dict, number: int) -> str:
    rows = []
    for index, item in enumerate(block["items"]):
        total = int(item["total"])
        columns = min(total, 10)
        lines = math.ceil(total / columns)
        icons = []
        for at in range(total):
            px, py = (at % columns) * CELL, (at // columns) * CELL
            lit = max(0.0, min(1.0, item["value"] - at))
            icons.append(f'<use class="ig-off" href="#ig-icon-{item["icon"]}" x="{px}" y="{py}" width="24" height="24"/>')
            if lit >= 1:
                icons.append(f'<use class="ig-on" href="#ig-icon-{item["icon"]}" x="{px}" y="{py}" width="24" '
                             f'height="24" style="--k:{min(at, 30)}"/>')
            elif lit > 0:
                clip = f"ig-clip-{number}-{index}"            # in the <use>'s own space: x, y are its move
                icons.append(f'<clipPath id="{clip}"><rect width="{24 * lit:.2f}" height="24"/>'
                             f'</clipPath><use class="ig-on" href="#ig-icon-{item["icon"]}" x="{px}" y="{py}" '
                             f'width="24" height="24" clip-path="url(#{clip})" style="--k:{min(at, 30)}"/>')
        said = f'{amount(item["value"])}/{amount(item["total"])}' + (f': {item["label"]}' if item["label"] else "")
        width, height = columns * CELL - 6, lines * CELL - 6
        label = f'<p class="ig-picto-label">{escape(item["label"])}</p>' if item["label"] else ""
        rows.append(f'<div class="ig-picto"><p class="ig-picto-n" aria-hidden="true"><strong>'
                    f'{escape(amount(item["value"]))}</strong><span>/{escape(amount(item["total"]))}</span></p>'
                    f'<div><svg class="ig-icons" viewBox="0 0 {width} {height}" width="{width * ICON_SCALE:.0f}" role="img" '
                    f'aria-label="{escape(said)}"><title>{escape(said)}</title>{"".join(icons)}</svg>{label}</div></div>')
    return f'<div class="ig-pictos">{"".join(rows)}</div>'
