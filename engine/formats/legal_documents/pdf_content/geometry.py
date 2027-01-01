"""The interpreter's limits and operator sets, matrices and boxes, colours and the PDF value helpers."""

from __future__ import annotations


IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MAX_OPERATORS = 2_000_000          # operators interpreted in one stream (a hostile file cannot loop forever)
MAX_FORM_DEPTH = 8
DEFAULT_WIDTH = 0.5                # em, when a font gives no width at all
FILL_OPERATORS = {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
CLEAR_OPERATORS = {b"n", b"S", b"s"}
SHOW_OPERATORS = {b"Tj", b"TJ", b"'", b'"'}


def mul(m: tuple, n: tuple) -> tuple:
    """m x n (PDF row-vector convention: a point is transformed by m first, then by n)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def apply(m: tuple, x: float, y: float) -> tuple[float, float]:
    return x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]


def bounds(points) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def transform_box(m: tuple, x0: float, y0: float, x1: float, y1: float) -> tuple:
    return bounds([apply(m, x0, y0), apply(m, x1, y0), apply(m, x0, y1), apply(m, x1, y1)])


def area(box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def intersection(a, b) -> float:
    return area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def center_inside(box, outer, margin: float = 0.0) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return outer[0] - margin <= cx <= outer[2] + margin and outer[1] - margin <= cy <= outer[3] + margin


def luminance(color) -> float | None:
    if color is None:
        return None
    r, g, b = color
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def is_dark(color, threshold: float = 0.25) -> bool:
    value = luminance(color)
    return value is not None and value <= threshold


def is_white(color, threshold: float = 0.95) -> bool:
    return color is not None and min(color) >= threshold


def _number(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _resolve(value):
    """The object behind an indirect reference (anything else unchanged)."""
    return value.get_object() if hasattr(value, "get_object") else value


def _raw_bytes(value) -> bytes:
    """The bytes of a PDF string operand (pypdf gives TextStringObject or ByteStringObject)."""
    original = getattr(value, "original_bytes", None)
    if original is not None:
        return bytes(original)
    if isinstance(value, bytes):
        return bytes(value)
    return str(value).encode("latin-1", errors="replace")
