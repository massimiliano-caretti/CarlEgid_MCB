"""
Plotted traces of a biosignal recording (Pillow): one lane per channel, a time axis in seconds from the start of
the recording, annotations as markers.

  generic   each channel scaled on its own (the 0.5-99.5 percentile range of the window, so one spike does not
            flatten the trace), its scale written next to the name; dense windows drawn as a min/max envelope per
            pixel column, so a long window of a fast signal keeps its peaks
  ECG       ECG paper when the recording is an ECG and its unit a voltage: 1 mm minor and 5 mm major grid,
            25 mm/s and 10 mm/mV (the standard paper speed and gain), a 1 mV calibration pulse per lead, the leads
            on their median baseline

The image is a picture of the file's values, with no interpretation; the caption says so.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from engine.formats.health.signals import Recording, is_ecg_lead, to_millivolts, window

TICK_STEPS = (0.04, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200, 14400)
LANE_PX = 90
LEFT_PX = 150
TOP_PX = 34
BOTTOM_PX = 44
ECG_MM_PER_S = 25.0
ECG_MM_PER_MV = 10.0
ECG_LANE_MM = 30.0
ECG_LEFT_MM = 22.0
ECG_MIN_PX_PER_MM = 2.0
MAX_ECG_WIDTH_PX = 16000           # ECG paper beyond this (about 5 minutes) would be a huge image: generic traces


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                              # Pillow before 10.1
        return ImageFont.load_default()


def _label(value: float) -> str:
    return f"{value:.4g}"


def _tick_step(duration: float, ticks: int = 10) -> float:
    for step in TICK_STEPS:
        if duration / step <= ticks:
            return step
    return TICK_STEPS[-1]


def _time_text(seconds: float) -> str:
    if seconds >= 3600:
        hours, rest = divmod(int(round(seconds)), 3600)
        return f"{hours}:{rest // 60:02d}:{rest % 60:02d}"
    if seconds >= 120:
        return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"
    return f"{seconds:g}"


def _draw_trace(draw: ImageDraw.ImageDraw, values: np.ndarray, x0: float, x1: float, to_y, color, width: int = 1):
    """values spread from x0 to x1; to_y maps a value to a pixel row. NaN = gaps."""
    count = values.size
    if count == 0:
        return
    span = max(1.0, x1 - x0)
    if count > 2 * span:
        columns = int(span)
        edges = np.linspace(0, count, columns + 1).astype(int)
        for column in range(columns):
            piece = values[edges[column]:max(edges[column] + 1, edges[column + 1])]
            piece = piece[np.isfinite(piece)]
            if piece.size:
                x = x0 + column
                draw.line([(x, to_y(piece.max())), (x, to_y(piece.min()))], fill=color, width=width)
        return
    xs = x0 + np.arange(count) * (span / max(1, count - 1))
    run: list[tuple[float, float]] = []
    for x, value in zip(xs, values):
        if math.isfinite(value):
            run.append((float(x), float(to_y(value))))
        elif run:
            if len(run) > 1:
                draw.line(run, fill=color, width=width)
            run = []
    if len(run) > 1:
        draw.line(run, fill=color, width=width)


def _annotations_in(recording: Recording, start: float, end: float):
    items = [a for a in recording.annotations + recording.markers if start <= a.onset <= end]
    return sorted(items, key=lambda a: a.onset)[:400]


def plot_recording(recording: Recording, out: Path, channels: list[int], start_s: float, duration_s: float,
                   width_px: int = 1600, title: str = "", ecg_paper: bool = True) -> Path:
    """The PNG of the window [start_s, start_s + duration_s) of the chosen channels."""
    data = []
    for index in channels:
        values, first = window(recording, index, start_s, duration_s)
        data.append((index, values, first))
    voltage = all(to_millivolts(np.zeros(1), recording.channels[i].unit) is not None for i, _, _ in data)
    ecg = recording.format == "HL7 aECG" or all(is_ecg_lead(recording.channels[i].name) for i, _, _ in data)
    paper_px = (ECG_LEFT_MM + duration_s * ECG_MM_PER_S + 4) * ECG_MIN_PX_PER_MM
    if ecg_paper and ecg and voltage and data and paper_px <= MAX_ECG_WIDTH_PX:
        return _plot_ecg(recording, out, data, start_s, duration_s, width_px, title)
    return _plot_generic(recording, out, data, start_s, duration_s, width_px, title)


def _time_axis(draw, left: float, right: float, top: float, bottom: float, start: float, duration: float, font,
               grid=(225, 225, 225), text=(60, 60, 60)):
    step = _tick_step(duration)
    first = math.ceil(start / step) * step
    tick = first
    while tick <= start + duration + 1e-9:
        x = left + (tick - start) / duration * (right - left)
        draw.line([(x, top), (x, bottom)], fill=grid)
        draw.line([(x, bottom), (x, bottom + 5)], fill=text)
        draw.text((x - 12, bottom + 8), _time_text(round(tick, 6)), fill=text, font=font)
        tick += step
    draw.text((right - 70, bottom + 24), "time (s)", fill=text, font=font)


def _plot_generic(recording, out, data, start, duration, width_px, title) -> Path:
    width = max(600, int(width_px))
    height = TOP_PX + BOTTOM_PX + LANE_PX * max(1, len(data))
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font = _font(13)
    small = _font(11)
    left, right = LEFT_PX, width - 16
    bottom = height - BOTTOM_PX
    draw.text((8, 8), title, fill=(20, 20, 20), font=font)
    _time_axis(draw, left, right, TOP_PX, bottom, start, duration, small)
    for lane, (index, values, first) in enumerate(data):
        channel = recording.channels[index]
        top = TOP_PX + lane * LANE_PX
        mid = top + LANE_PX / 2
        good = values[np.isfinite(values)] if values.size else values
        if good.size:
            low, high = (float(v) for v in np.percentile(good, [0.5, 99.5]))
        else:
            low, high = -1.0, 1.0
        if high <= low:
            high, low = low + 1.0, low - 1.0
        centre = (high + low) / 2
        half = (high - low) / 2 * 1.1
        scale = (LANE_PX / 2 - 4) / half

        def to_y(value, mid=mid, centre=centre, scale=scale, top=top):
            return min(top + LANE_PX - 1, max(top + 1, mid - (value - centre) * scale))

        draw.line([(left, top + LANE_PX), (right, top + LANE_PX)], fill=(235, 235, 235))
        draw.text((8, mid - 16), (channel.name or f"channel {index + 1}")[:20], fill=(20, 20, 20), font=font)
        draw.text((8, mid + 2), f"±{_label(half)} {channel.unit}".strip(), fill=(110, 110, 110), font=small)
        if values.size and channel.fs:
            x0 = left + (first - start) / duration * (right - left)
            x1 = x0 + values.size / channel.fs / duration * (right - left)
            _draw_trace(draw, values, x0, x1, to_y, (25, 70, 160))
    for item in _annotations_in(recording, start, start + duration):
        x = left + (item.onset - start) / duration * (right - left)
        for y in range(TOP_PX, bottom, 8):
            draw.line([(x, y), (x, y + 4)], fill=(200, 60, 60))
        draw.text((min(x + 3, width - 120), TOP_PX - 14), item.text[:24], fill=(170, 40, 40), font=small)
    draw.text((left, height - 16), "Values as recorded in the file; no interpretation. "
              "CarlEgid is not a medical device.", fill=(120, 120, 120), font=small)
    image.save(out, "PNG", optimize=True)
    return Path(out)


def _plot_ecg(recording, out, data, start, duration, width_px, title) -> Path:
    total_mm = ECG_LEFT_MM + duration * ECG_MM_PER_S + 4
    px_mm = max(ECG_MIN_PX_PER_MM, min(12.0, width_px / total_mm))
    lane_px = ECG_LANE_MM * px_mm
    top_px = 34
    width = int(total_mm * px_mm)
    height = int(top_px + lane_px * len(data) + 40)
    image = Image.new("RGB", (width, height), (255, 250, 250))
    draw = ImageDraw.Draw(image)
    font = _font(max(11, int(px_mm * 3)))
    small = _font(11)
    left = ECG_LEFT_MM * px_mm
    right = left + duration * ECG_MM_PER_S * px_mm
    grid_top, grid_bottom = top_px, top_px + lane_px * len(data)
    columns = int((right - left) / px_mm) + 1
    rows = int((grid_bottom - grid_top) / px_mm) + 1
    for major in (False, True):                     # minor lines first, the major (5 mm) ones over them
        color = (240, 160, 160) if major else (250, 215, 215)
        for c in range(columns):
            if (c % 5 == 0) == major:
                x = left + c * px_mm
                draw.line([(x, grid_top), (x, grid_bottom)], fill=color)
        for r in range(rows):
            if (r % 5 == 0) == major:
                y = grid_top + r * px_mm
                draw.line([(left, y), (right, y)], fill=color)
    draw.text((8, 8), title, fill=(20, 20, 20), font=small)
    for lane, (index, values, first) in enumerate(data):
        channel = recording.channels[index]
        millivolts = to_millivolts(values, channel.unit)
        top = grid_top + lane * lane_px
        mid = top + lane_px / 2
        good = millivolts[np.isfinite(millivolts)] if millivolts.size else millivolts
        baseline = float(np.median(good)) if good.size else 0.0

        def to_y(value, mid=mid, baseline=baseline):
            return mid - (value - baseline) * ECG_MM_PER_MV * px_mm

        draw.text((4, mid - lane_px / 2 + 4), (channel.name or f"lead {index + 1}")[:10], fill=(0, 0, 0), font=font)
        # 1 mV calibration pulse, 0.2 s wide, before the trace
        x0 = left - 8 * px_mm
        pulse = [(x0, mid), (x0 + px_mm, mid), (x0 + px_mm, mid - 10 * px_mm), (x0 + 6 * px_mm, mid - 10 * px_mm),
                 (x0 + 6 * px_mm, mid), (x0 + 7 * px_mm, mid)]
        draw.line(pulse, fill=(0, 0, 0), width=2)
        if millivolts.size and channel.fs:
            x_start = left + (first - start) * ECG_MM_PER_S * px_mm
            x_end = x_start + millivolts.size / channel.fs * ECG_MM_PER_S * px_mm
            _draw_trace(draw, millivolts, x_start, x_end, to_y, (0, 0, 0), width=max(1, int(px_mm / 3)))
    step = 1.0 if duration <= 30 else _tick_step(duration)
    tick = math.ceil(start / step) * step
    while tick <= start + duration + 1e-9:
        x = left + (tick - start) * ECG_MM_PER_S * px_mm
        draw.line([(x, grid_bottom), (x, grid_bottom + 5)], fill=(90, 40, 40))
        draw.text((x - 8, grid_bottom + 7), _time_text(round(tick, 6)), fill=(90, 40, 40), font=small)
        tick += step
    for item in _annotations_in(recording, start, start + duration):
        x = left + (item.onset - start) * ECG_MM_PER_S * px_mm
        draw.text((min(x - 3, width - 90), grid_top - 13), item.text[:16], fill=(20, 60, 170), font=small)
    draw.text((left, height - 16), "25 mm/s, 10 mm/mV, time (s). Values as recorded; no interpretation. "
              "CarlEgid is not a medical device.", fill=(110, 60, 60), font=small)
    image.save(out, "PNG", optimize=True)
    return Path(out)
