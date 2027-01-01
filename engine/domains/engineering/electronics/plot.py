"""
Line charts as standalone SVG (no plotting library in the engine's environment): simulation results (time plots,
Bode plots with a logarithmic frequency axis), serial-monitor data, logic levels. Drawn from computed values only;
every label is escaped. Long series are thinned to MAX_POINTS per line (min / max kept per bucket so peaks show).
"""

from __future__ import annotations

import html
import math

import numpy as np

WIDTH, HEIGHT = 820, 440
LEFT, RIGHT, TOP, BOTTOM = 75, 170, 40, 55
PALETTE = ("#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf")
MAX_POINTS = 1500


def _ticks(low: float, high: float, count: int = 6) -> list[float]:
    if not (math.isfinite(low) and math.isfinite(high)) or high <= low:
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
    if value == 0:
        return "0"
    magnitude = abs(value)
    for suffix, factor in (("G", 1e9), ("M", 1e6), ("k", 1e3), ("", 1.0), ("m", 1e-3), ("µ", 1e-6), ("n", 1e-9),
                           ("p", 1e-12)):
        if magnitude >= factor * 0.999:
            return f"{value / factor:.3g}{suffix}"
    return f"{value:.2g}"


def _thin(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if len(x) <= MAX_POINTS:
        return x, y
    buckets = MAX_POINTS // 2
    edges = np.linspace(0, len(x), buckets + 1).astype(int)
    xs, ys = [], []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        low, high = a + int(np.argmin(y[a:b])), a + int(np.argmax(y[a:b]))
        for index in sorted({low, high}):
            xs.append(x[index])
            ys.append(y[index])
    return np.asarray(xs), np.asarray(ys)


def line_chart(x, series: list[tuple[str, object]], *, title: str, x_label: str, y_label: str,
               log_x: bool = False, step: bool = False) -> str:
    """series: (name, values) with values aligned to x. step=True draws logic levels (horizontal then vertical)."""
    x = np.asarray(x, dtype=float)
    if len(x) == 0 or not series:
        raise ValueError("nothing to draw")
    if log_x:
        keep = x > 0
        x = x[keep]
        series = [(name, np.asarray(values, dtype=float)[keep]) for name, values in series]
        tx = np.log10(x)
    else:
        series = [(name, np.asarray(values, dtype=float)) for name, values in series]
        tx = x
    finite = np.concatenate([values[np.isfinite(values)] for _name, values in series] or [np.zeros(1)])
    y_low, y_high = (float(finite.min()), float(finite.max())) if finite.size else (0.0, 1.0)
    if y_high - y_low < 1e-12:
        y_low, y_high = y_low - 1, y_high + 1
    pad = (y_high - y_low) * 0.05
    y_low, y_high = y_low - pad, y_high + pad
    x_low, x_high = float(tx.min()), float(tx.max())
    if x_high - x_low < 1e-15:
        x_high = x_low + 1
    plot_w, plot_h = WIDTH - LEFT - RIGHT, HEIGHT - TOP - BOTTOM

    def sx(value: float) -> float:
        return LEFT + (value - x_low) / (x_high - x_low) * plot_w

    def sy(value: float) -> float:
        return TOP + plot_h - (value - y_low) / (y_high - y_low) * plot_h

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} '
             f'{HEIGHT}" font-family="sans-serif" font-size="12">', f'<rect width="{WIDTH}" height="{HEIGHT}" '
             'fill="#ffffff"/>', f'<text x="{LEFT + plot_w / 2}" y="22" text-anchor="middle" font-size="15">'
             f'{html.escape(title)}</text>']
    for tick in _ticks(y_low, y_high):
        y = sy(tick)
        parts.append(f'<line x1="{LEFT}" y1="{y:.1f}" x2="{LEFT + plot_w}" y2="{y:.1f}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{LEFT - 6}" y="{y + 4:.1f}" text-anchor="end">{html.escape(_label(tick))}</text>')
    if log_x:
        x_ticks = [float(d) for d in range(math.floor(x_low), math.ceil(x_high) + 1) if x_low <= d <= x_high]
        x_text = [_label(10 ** d) for d in x_ticks]
    else:
        x_ticks = _ticks(x_low, x_high)
        x_text = [_label(t) for t in x_ticks]
    for tick, text in zip(x_ticks, x_text):
        x_pos = sx(tick)
        parts.append(f'<line x1="{x_pos:.1f}" y1="{TOP}" x2="{x_pos:.1f}" y2="{TOP + plot_h}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{x_pos:.1f}" y="{TOP + plot_h + 16}" text-anchor="middle">{html.escape(text)}</text>')
    parts.append(f'<rect x="{LEFT}" y="{TOP}" width="{plot_w}" height="{plot_h}" fill="none" stroke="#475569"/>')
    parts.append(f'<text x="{LEFT + plot_w / 2}" y="{HEIGHT - 12}" text-anchor="middle">{html.escape(x_label)}</text>')
    parts.append(f'<text x="16" y="{TOP + plot_h / 2}" text-anchor="middle" transform="rotate(-90 16 '
                 f'{TOP + plot_h / 2})">{html.escape(y_label)}</text>')
    for index, (name, values) in enumerate(series[: len(PALETTE)]):
        colour = PALETTE[index % len(PALETTE)]
        xs, ys = _thin(tx, values)
        points = []
        previous = None
        for xv, yv in zip(xs, ys):
            if not math.isfinite(yv):
                continue
            if step and previous is not None:
                points.append(f"{sx(xv):.1f},{sy(previous):.1f}")
            points.append(f"{sx(xv):.1f},{sy(yv):.1f}")
            previous = yv
        if points:
            parts.append(f'<polyline fill="none" stroke="{colour}" stroke-width="1.6" points="{" ".join(points)}"/>')
        legend_y = TOP + 14 + index * 18
        parts.append(f'<line x1="{WIDTH - RIGHT + 12}" y1="{legend_y - 4}" x2="{WIDTH - RIGHT + 32}" '
                     f'y2="{legend_y - 4}" stroke="{colour}" stroke-width="3"/>')
        parts.append(f'<text x="{WIDTH - RIGHT + 38}" y="{legend_y}">{html.escape(str(name)[:22])}</text>')
    parts.append("</svg>")
    return "\n".join(parts)
