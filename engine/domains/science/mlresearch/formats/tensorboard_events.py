"""TensorBoard event files: scalar series per tag (TFRecord framing, protobuf events)."""

from __future__ import annotations

import math
import struct
from pathlib import Path

from engine.domains.science.mlresearch.formats.common import MAX_EVENTS, FormatError
from engine.domains.science.mlresearch.formats.protobuf import _signed, _text, fields

# --------------------------------------------------------------------------- #
# TensorBoard event files
# --------------------------------------------------------------------------- #

def _tensor_scalar(data: bytes, span: tuple[int, int]) -> float | None:
    dtype, content = None, None
    floats: list[float] = []
    for number, wire, value in fields(data, *span):
        if number == 1 and wire == 0:
            dtype = value
        elif number == 4 and wire == 2:
            content = bytes(data[value[0]:value[1]])
        elif number == 5 and wire == 2:                                       # packed float_val
            raw = bytes(data[value[0]:value[1]])
            floats.extend(struct.unpack(f"<{len(raw) // 4}f", raw))
        elif number == 5 and wire == 5:
            floats.append(struct.unpack("<f", value)[0])
        elif number == 6 and wire == 2:                                       # packed double_val
            raw = bytes(data[value[0]:value[1]])
            floats.extend(struct.unpack(f"<{len(raw) // 8}d", raw))
        elif number == 6 and wire == 1:
            floats.append(struct.unpack("<d", value)[0])
    if floats:
        return floats[0]
    if content:
        if dtype == 2 and len(content) == 8:                                  # DT_DOUBLE
            return struct.unpack("<d", content)[0]
        if len(content) == 4 and dtype in (None, 1):                          # DT_FLOAT
            return struct.unpack("<f", content)[0]
    return None


def read_tensorboard(path: str | Path) -> dict:
    """Scalar series of one event file (or every event file of a folder)."""
    target = Path(path)
    files = sorted(target.rglob("events.out.tfevents.*")) if target.is_dir() else [target]
    if not files:
        raise FormatError(f"{target}: no TensorBoard event file (events.out.tfevents.*)")
    series: dict[str, list[tuple[int, float, float]]] = {}
    events = 0
    for file in files:
        data = file.read_bytes()
        pos = 0
        while pos + 12 <= len(data):
            (length,) = struct.unpack("<Q", data[pos:pos + 8])
            start = pos + 12
            end = start + length
            if end + 4 > len(data):
                break                                                         # a file still being written
            events += 1
            if events > MAX_EVENTS:
                break
            wall, step, summary = 0.0, 0, None
            for number, wire, value in fields(data, start, end):
                if number == 1 and wire == 1:
                    wall = struct.unpack("<d", value)[0]
                elif number == 2 and wire == 0:
                    step = _signed(value)
                elif number == 5 and wire == 2:
                    summary = value
            if summary is not None:
                for number, wire, value in fields(data, *summary):
                    if number != 1 or wire != 2:
                        continue
                    tag, scalar = "", None
                    for n2, w2, v2 in fields(data, *value):
                        if n2 == 1 and w2 == 2:
                            tag = _text(data, v2)
                        elif n2 == 2 and w2 == 5:
                            scalar = struct.unpack("<f", v2)[0]
                        elif n2 == 8 and w2 == 2 and scalar is None:
                            scalar = _tensor_scalar(data, v2)
                    if tag and scalar is not None:
                        series.setdefault(tag, []).append((step, scalar, wall))
            pos = end + 4
    tags = {}
    for tag, points in series.items():
        points.sort(key=lambda p: (p[0], p[2]))
        values = [p[1] for p in points]
        finite = [v for v in values if math.isfinite(v)]
        tags[tag] = {"points": len(points), "first": {"step": points[0][0], "value": values[0]},
                     "last": {"step": points[-1][0], "value": values[-1]},
                     "min": min(finite) if finite else None, "max": max(finite) if finite else None,
                     "non_finite": len(values) - len(finite)}
    return {"format": "tensorboard", "files": [str(f) for f in files], "events": events, "tags": tags,
            "series": {tag: [(s, v) for s, v, _ in points] for tag, points in series.items()}}
