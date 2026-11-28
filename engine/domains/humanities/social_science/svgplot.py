"""
Factor maps, bar charts and line charts as standalone SVG files (no plotting library in the engine): drawn from
computed coordinates only, shown in the side panel and kept in the chat's outputs folder.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

PALETTE = ("#2563eb", "#dc2626", "#16a34a", "#9333ea", "#ea580c", "#0891b2", "#be185d", "#4d7c0f", "#475569",
           "#b45309")
WIDTH, HEIGHT, MARGIN = 900, 680, 60
MAX_POINTS = 400


def factor_map(points: list[dict], *, title: str, x_label: str, y_label: str) -> str:
    """points: {"label", "x", "y", "group"? (colour), "supplementary"? (italic, grey)}."""
    points = points[:MAX_POINTS]
    if not points:
        raise ValueError("nothing to draw")
    xs = [p["x"] for p in points] + [0.0]
    ys = [p["y"] for p in points] + [0.0]
    span_x = (max(xs) - min(xs)) or 1.0
    span_y = (max(ys) - min(ys)) or 1.0
    min_x, max_x = min(xs) - 0.08 * span_x, max(xs) + 0.08 * span_x
    min_y, max_y = min(ys) - 0.08 * span_y, max(ys) + 0.08 * span_y

    def sx(x: float) -> float:
        return MARGIN + (x - min_x) / (max_x - min_x) * (WIDTH - 2 * MARGIN)

    def sy(y: float) -> float:
        return HEIGHT - MARGIN - (y - min_y) / (max_y - min_y) * (HEIGHT - 2 * MARGIN)

    groups = list(dict.fromkeys(str(p.get("group", "")) for p in points))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
             f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" font-size="12">',
             f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
             f'<text x="{WIDTH / 2}" y="24" text-anchor="middle" font-size="16">{escape(title)}</text>',
             f'<line x1="{MARGIN}" y1="{sy(0):.1f}" x2="{WIDTH - MARGIN}" y2="{sy(0):.1f}" stroke="#94a3b8" '
             'stroke-dasharray="4 4"/>',
             f'<line x1="{sx(0):.1f}" y1="{MARGIN}" x2="{sx(0):.1f}" y2="{HEIGHT - MARGIN}" stroke="#94a3b8" '
             'stroke-dasharray="4 4"/>',
             f'<text x="{WIDTH - MARGIN}" y="{HEIGHT - 20}" text-anchor="end">{escape(x_label)}</text>',
             f'<text x="20" y="{MARGIN - 12}">{escape(y_label)}</text>']
    for point in points:
        colour = "#64748b" if point.get("supplementary") else PALETTE[groups.index(str(point.get("group", "")))
                                                                      % len(PALETTE)]
        x, y = sx(point["x"]), sy(point["y"])
        style = ' font-style="italic"' if point.get("supplementary") else ""
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{colour}"/>')
        parts.append(f'<text x="{x + 5:.1f}" y="{y - 5:.1f}" fill="{colour}"{style}>{escape(str(point["label"]))}</text>')
    if len(groups) > 1:
        for index, group in enumerate(groups):
            colour = PALETTE[index % len(PALETTE)]
            parts.append(f'<rect x="{WIDTH - MARGIN - 150}" y="{MARGIN + index * 18}" width="10" height="10" '
                         f'fill="{colour}"/><text x="{WIDTH - MARGIN - 134}" y="{MARGIN + index * 18 + 9}">'
                         f'{escape(group)}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def bar_chart(values: list[tuple[str, float]], *, title: str) -> str:
    """Horizontal bars (eigenvalues, class sizes, term chi2...)."""
    values = values[:40]
    if not values:
        raise ValueError("nothing to draw")
    top = max(abs(v) for _l, v in values) or 1.0
    height = 60 + 22 * len(values)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" font-family="sans-serif" '
             'font-size="12">', f'<rect width="{WIDTH}" height="{height}" fill="#ffffff"/>',
             f'<text x="{WIDTH / 2}" y="24" text-anchor="middle" font-size="16">{escape(title)}</text>']
    for index, (label, value) in enumerate(values):
        y = 44 + 22 * index
        width = abs(value) / top * (WIDTH - 360)
        parts.append(f'<text x="200" y="{y + 13}" text-anchor="end">{escape(str(label))[:40]}</text>')
        parts.append(f'<rect x="210" y="{y}" width="{width:.1f}" height="16" fill="{PALETTE[0]}"/>')
        parts.append(f'<text x="{216 + width:.1f}" y="{y + 13}">{value:g}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def line_chart(series: dict[str, list[tuple[str, float]]], *, title: str, y_label: str = "") -> str:
    """One line per series over ordered x labels (dates, session numbers): longitudinal scores."""
    series = {name: points for name, points in series.items() if points}
    if not series:
        raise ValueError("nothing to draw")
    labels = sorted({label for points in series.values() for label, _v in points})[:MAX_POINTS]
    values = [v for points in series.values() for _l, v in points]
    low, high = min(values + [0.0]), max(values) or 1.0
    span = (high - low) or 1.0
    step = (WIDTH - 2 * MARGIN) / max(len(labels) - 1, 1)

    def sx(label: str) -> float:
        return MARGIN + labels.index(label) * step

    def sy(value: float) -> float:
        return HEIGHT - MARGIN - (value - low) / span * (HEIGHT - 2 * MARGIN)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
             f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" font-size="12">',
             f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
             f'<text x="{WIDTH / 2}" y="24" text-anchor="middle" font-size="16">{escape(title)}</text>',
             f'<line x1="{MARGIN}" y1="{HEIGHT - MARGIN}" x2="{WIDTH - MARGIN}" y2="{HEIGHT - MARGIN}" '
             'stroke="#94a3b8"/>',
             f'<line x1="{MARGIN}" y1="{MARGIN}" x2="{MARGIN}" y2="{HEIGHT - MARGIN}" stroke="#94a3b8"/>',
             f'<text x="20" y="{MARGIN - 12}">{escape(y_label)}</text>',
             f'<text x="{MARGIN - 8}" y="{sy(high) + 4:.1f}" text-anchor="end">{high:g}</text>',
             f'<text x="{MARGIN - 8}" y="{sy(low) + 4:.1f}" text-anchor="end">{low:g}</text>']
    for label in labels:
        parts.append(f'<text x="{sx(label):.1f}" y="{HEIGHT - MARGIN + 18}" text-anchor="middle">'
                     f'{escape(str(label))[:12]}</text>')
    for index, (name, points) in enumerate(series.items()):
        colour = PALETTE[index % len(PALETTE)]
        coords = " ".join(f"{sx(label):.1f},{sy(value):.1f}" for label, value in sorted(points))
        parts.append(f'<polyline points="{coords}" fill="none" stroke="{colour}" stroke-width="2"/>')
        for label, value in points:
            parts.append(f'<circle cx="{sx(label):.1f}" cy="{sy(value):.1f}" r="3.5" fill="{colour}"/>')
        parts.append(f'<rect x="{WIDTH - MARGIN - 150}" y="{MARGIN + index * 18}" width="10" height="10" '
                     f'fill="{colour}"/><text x="{WIDTH - MARGIN - 134}" y="{MARGIN + index * 18 + 9}">'
                     f'{escape(name)}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"
