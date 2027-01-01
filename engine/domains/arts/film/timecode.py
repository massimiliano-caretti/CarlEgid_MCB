"""
SMPTE timecode arithmetic: frames <-> "HH:MM:SS:FF" (non drop-frame, ':' separators) and drop-frame
("HH:MM:SS;FF", 29.97 and 59.94 only: frame numbers 0-1 / 0-3 are skipped at every minute except each tenth minute,
so the timecode stays in step with the wall clock). Rates are exact fractions (23.976 = 24000/1001).
"""

from __future__ import annotations

import re
from fractions import Fraction

from engine.domains.arts.film import FilmError

NAMED_RATES = {
    "23.976": Fraction(24000, 1001), "23.98": Fraction(24000, 1001), "24": Fraction(24), "25": Fraction(25),
    "29.97": Fraction(30000, 1001), "30": Fraction(30), "47.952": Fraction(48000, 1001), "48": Fraction(48),
    "50": Fraction(50), "59.94": Fraction(60000, 1001), "60": Fraction(60), "119.88": Fraction(120000, 1001),
    "120": Fraction(120),
}
TC_PATTERN = re.compile(r"^\s*(-)?(\d{1,2})[:.](\d{2})[:.](\d{2})([:;.,])(\d{2,3})\s*$")


def parse_rate(value) -> Fraction:
    """23.976, "29.97", "30000/1001", 25 -> an exact frame rate."""
    if isinstance(value, Fraction):
        rate = value
    else:
        text = str(value).strip().lower().replace("fps", "").replace("p", "").strip()
        if text in NAMED_RATES:
            rate = NAMED_RATES[text]
        elif "/" in text:
            top, _, bottom = text.partition("/")
            try:
                rate = Fraction(int(top), int(bottom))
            except (ValueError, ZeroDivisionError) as exc:
                raise FilmError(f"frame rate not understood: {value}") from exc
        else:
            try:
                number = float(text)
            except ValueError as exc:
                raise FilmError(f"frame rate not understood: {value}") from exc
            close = [r for k, r in NAMED_RATES.items() if abs(float(r) - number) < 0.006]
            rate = close[0] if close else Fraction(text).limit_denominator(1001)
    if not 1 <= rate <= 1000:
        raise FilmError(f"frame rate out of range: {value}")
    return rate


def nominal(rate: Fraction) -> int:
    """The frame count of a timecode second (30 for 29.97)."""
    return int(round(float(rate)))


def drop_allowed(rate: Fraction) -> bool:
    return rate.denominator == 1001 and nominal(rate) in (30, 60)


def _drop_count(rate: Fraction) -> int:
    return 2 * nominal(rate) // 30


def frames_to_tc(frames: int, rate, drop: bool = False) -> str:
    rate = parse_rate(rate)
    if drop and not drop_allowed(rate):
        raise FilmError("drop-frame timecode exists only at 29.97 and 59.94 fps")
    sign = "-" if frames < 0 else ""
    frames = abs(int(frames))
    base = nominal(rate)
    if drop:
        dropped = _drop_count(rate)
        per_10_min = int(round(float(rate) * 600))
        per_min = base * 60 - dropped
        tens, rest = divmod(frames, per_10_min)
        frames += dropped * 9 * tens + (dropped * ((rest - dropped) // per_min) if rest > dropped else 0)
    ff = frames % base
    seconds = frames // base
    return f"{sign}{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}{';' if drop else ':'}{ff:02d}"


def tc_to_frames(text: str, rate, drop: bool | None = None) -> int:
    """'01:00:00:00' -> frames; a ';' (or drop=True) reads it as drop-frame."""
    rate = parse_rate(rate)
    match = TC_PATTERN.match(str(text))
    if not match:
        raise FilmError(f"timecode not understood: {text} (expected HH:MM:SS:FF)")
    sign, hh, mm, ss, separator, ff = match.groups()
    hh, mm, ss, ff = int(hh), int(mm), int(ss), int(ff)
    base = nominal(rate)
    if mm > 59 or ss > 59 or ff >= base:
        raise FilmError(f"timecode out of range at {base} fps: {text}")
    is_drop = (separator in ";,") if drop is None else drop
    if is_drop and not drop_allowed(rate):
        raise FilmError("drop-frame timecode exists only at 29.97 and 59.94 fps")
    frames = (hh * 3600 + mm * 60 + ss) * base + ff
    if is_drop:
        dropped = _drop_count(rate)
        if ss == 0 and ff < dropped and mm % 10:
            raise FilmError(f"{text} does not exist in drop-frame timecode (frames 0-{dropped - 1} are skipped)")
        minutes = hh * 60 + mm
        frames -= dropped * (minutes - minutes // 10)
    return -frames if sign else frames


def seconds_to_frames(seconds: float, rate) -> int:
    return int(round(float(seconds) * float(parse_rate(rate))))


def frames_to_seconds(frames: int, rate) -> float:
    return float(Fraction(int(frames)) / parse_rate(rate))


def to_frames(value, rate) -> int:
    """A timecode string, 'N f' / 'Nf' frames, or seconds (number or '12.5s') -> frames."""
    if isinstance(value, bool):
        raise FilmError("a time is needed, not true / false")
    if isinstance(value, (int, float)):
        return seconds_to_frames(value, rate)
    text = str(value).strip().lower()
    if TC_PATTERN.match(text):
        return tc_to_frames(text, rate)
    if text.endswith("f") and text[:-1].strip().lstrip("-").isdigit():
        return int(text[:-1])
    try:
        return seconds_to_frames(float(text.rstrip("s").strip()), rate)
    except ValueError as exc:
        raise FilmError(f"time not understood: {value} (timecode, '120f' or seconds)") from exc


def describe(frames: int, rate, drop: bool = False) -> dict:
    rate = parse_rate(rate)
    return {"timecode": frames_to_tc(frames, rate, drop), "frames": int(frames),
            "seconds": round(frames_to_seconds(frames, rate), 6), "fps": _rate_text(rate), "drop_frame": drop}


def _rate_text(rate: Fraction) -> str:
    return str(rate.numerator) if rate.denominator == 1 else f"{float(rate):.3f}".rstrip("0").rstrip(".")


def compute(action: str, rate, values: list, drop: bool = False, to_rate=None) -> dict:
    """The film_timecode tool: convert, add, subtract, duration, convert_rate (same real time at another rate)."""
    rate = parse_rate(rate)
    frames = [to_frames(v, rate) for v in values]
    if not frames:
        raise FilmError("give at least one time")
    if action == "convert":
        return {"results": [describe(f, rate, drop) for f in frames]}
    if action == "add":
        return {"result": describe(sum(frames), rate, drop)}
    if action == "subtract":
        return {"result": describe(frames[0] - sum(frames[1:]), rate, drop)}
    if action == "duration":
        if len(frames) != 2:
            raise FilmError("duration needs an in and an out point")
        return {"result": describe(frames[1] - frames[0], rate, drop), "note": "out point exclusive"}
    if action == "convert_rate":
        target = parse_rate(to_rate or rate)
        converted = [int(round(Fraction(f) * target / rate)) for f in frames]
        target_drop = drop and drop_allowed(target)
        return {"from_fps": _rate_text(rate), "to_fps": _rate_text(target),
                "results": [describe(f, target, target_drop) for f in converted]}
    raise FilmError("action must be convert | add | subtract | duration | convert_rate")
