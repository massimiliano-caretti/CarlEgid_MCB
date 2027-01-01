"""
Charts of the Biology agent's results as standalone SVG (no plotting library in the engine's environment): data as
markers, models as lines, linear axes with round ticks (or a logarithmic y axis), a legend. Every label is escaped.
"""

from __future__ import annotations

import html
import math

from engine.domains.science.biology.numeric import Report

WIDTH, HEIGHT = 760, 460
LEFT, RIGHT, TOP, BOTTOM = 70, 180, 40, 55
PALETTE = ("#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf", "#7f7f7f",
           "#bcbd22")


def _ticks(low: float, high: float, count: int = 6) -> list[float]:
    if high <= low:
        high = low + 1.0
    raw = (high - low) / count
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
    start = math.ceil(low / step) * step
    ticks, value = [], start
    while value <= high + step * 1e-9:
        ticks.append(round(value, 12))
        value += step
    return ticks


def _label(value: float) -> str:
    return f"{value:.4g}"


def svg_chart(report: Report) -> str:
    series = [s for s in report.series if s.x and s.y]
    if not series:
        return ""
    log_y = report.log_y and all(v > 0 for s in series for v in s.y)
    xs = [v for s in series for v in s.x if math.isfinite(v)]
    ys = [(math.log10(v) if log_y else v) for s in series for v in s.y if math.isfinite(v) and (v > 0 or not log_y)]
    if not xs or not ys:
        return ""
    x_low, x_high = min(xs), max(xs)
    y_low, y_high = min(ys), max(ys)
    if y_low == y_high:
        y_low, y_high = y_low - 1, y_high + 1
    if x_low == x_high:
        x_low, x_high = x_low - 1, x_high + 1
    pad = (y_high - y_low) * 0.05
    y_low, y_high = y_low - pad, y_high + pad
    plot_w, plot_h = WIDTH - LEFT - RIGHT, HEIGHT - TOP - BOTTOM

    def px(x: float) -> float:
        return LEFT + (x - x_low) / (x_high - x_low) * plot_w

    def py(y: float) -> float:
        value = math.log10(y) if log_y else y
        return TOP + plot_h - (value - y_low) / (y_high - y_low) * plot_h

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
           f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" font-size="12">',
           f'<rect width="{WIDTH}" height="{HEIGHT}" fill="white"/>',
           f'<text x="{WIDTH / 2:.0f}" y="22" text-anchor="middle" font-size="15">{html.escape(report.title)}</text>',
           f'<rect x="{LEFT}" y="{TOP}" width="{plot_w}" height="{plot_h}" fill="none" stroke="#333"/>']
    for tick in _ticks(x_low, x_high):
        x = px(tick)
        out.append(f'<line x1="{x:.1f}" y1="{TOP + plot_h}" x2="{x:.1f}" y2="{TOP + plot_h + 5}" stroke="#333"/>'
                   f'<text x="{x:.1f}" y="{TOP + plot_h + 18}" text-anchor="middle">{_label(tick)}</text>')
    for tick in _ticks(y_low, y_high):
        y = TOP + plot_h - (tick - y_low) / (y_high - y_low) * plot_h
        shown = _label(10 ** tick) if log_y else _label(tick)
        out.append(f'<line x1="{LEFT - 5}" y1="{y:.1f}" x2="{LEFT}" y2="{y:.1f}" stroke="#333"/>'
                   f'<line x1="{LEFT}" y1="{y:.1f}" x2="{LEFT + plot_w}" y2="{y:.1f}" stroke="#eee"/>'
                   f'<text x="{LEFT - 8}" y="{y + 4:.1f}" text-anchor="end">{shown}</text>')
    out.append(f'<text x="{LEFT + plot_w / 2:.0f}" y="{HEIGHT - 12}" text-anchor="middle">'
               f'{html.escape(report.x_label)}</text>')
    out.append(f'<text transform="translate(16 {TOP + plot_h / 2:.0f}) rotate(-90)" text-anchor="middle">'
               f'{html.escape(report.y_label + (" (log scale)" if log_y else ""))}</text>')
    for number, item in enumerate(series[:12]):
        colour = PALETTE[number % len(PALETTE)]
        pairs = [(px(x), py(y)) for x, y in zip(item.x, item.y)
                 if math.isfinite(x) and math.isfinite(y) and (y > 0 or not log_y)]
        if item.points:
            out += [f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{colour}"/>' for x, y in pairs]
        elif pairs:
            out.append(f'<polyline fill="none" stroke="{colour}" stroke-width="2" points="'
                       + " ".join(f"{x:.1f},{y:.1f}" for x, y in pairs) + '"/>')
        legend_y = TOP + 10 + number * 18
        marker = (f'<circle cx="{WIDTH - RIGHT + 22}" cy="{legend_y}" r="4" fill="{colour}"/>' if item.points else
                  f'<line x1="{WIDTH - RIGHT + 14}" y1="{legend_y}" x2="{WIDTH - RIGHT + 30}" y2="{legend_y}" '
                  f'stroke="{colour}" stroke-width="2"/>')
        out.append(marker + f'<text x="{WIDTH - RIGHT + 36}" y="{legend_y + 4}">{html.escape(item.label[:24])}</text>')
    out.append("</svg>")
    return "\n".join(out)
