"""
A length in seconds asked of extend_video becomes a number of segments, told to the person BEFORE anything runs
(the owner, 2026-11-22: "at least 12 s" got a 2 s clip, and the limit was told only after generating).

Segments last what one generation makes (comfyui.video_model.length frames, 49 at 24 fps = about 2 s); when more
than one call's extensions would be needed, each segment gets longer, up to the model's cap per clip. A length one
call cannot reach is refused with the limit. The first call with a length answers with the PLAN only (segments,
seconds, limits) for CarlEgid to tell the person; the same call again (same video, same length) generates. Pure
arithmetic, no model.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

PLAN = ("Plan only, nothing generated yet: {asked:.0f} s asked; the video lasts {have:.1f} s now, so {count} "
        "extension(s) of about {segment:.1f} s each make about {total:.1f} s (one call extends at most {most} times, "
        "one segment lasts at most {cap:.1f} s; several minutes per segment). Tell the person this plan and these "
        "limits now, then call extend_video again with the same path and duration_seconds to generate it.")
UNREACHABLE = ("Not generated: {asked:.0f} s asked; from this {have:.1f} s video one call reaches at most {reach:.0f} "
               "s ({most} extensions of at most {cap:.1f} s each). Tell the person this limit BEFORE generating "
               "anything, and offer the longest that fits.")

_TOLD: dict[str, tuple[str, float]] = {}            # chat -> the plan told last (video, seconds): the next call runs it


def _wan_frames(frames: int) -> int:
    return max(1, (int(frames) - 1) // 4 * 4 + 1)


def plan(asked: float, have: float, config: dict, length: Any, most: int, cap: int) -> tuple[int, int] | str:
    """(extensions, frames per segment) for `asked` seconds from a video of `have` seconds, or the refusal text."""
    fps = float(config.get("fps", 24) or 24)
    try:
        frames = _wan_frames(int(length or config.get("length", 49) or 49))
    except (TypeError, ValueError):
        frames = _wan_frames(int(config.get("length", 49) or 49))
    frames = min(frames, _wan_frames(cap))
    remaining = max(0.0, float(asked) - float(have))
    count = max(1, math.ceil(remaining / ((frames - 1) / fps) - 1e-9))
    if count > most:
        frames = _wan_frames(math.ceil(remaining / most * fps) + 4)
        count = most
        if frames > cap:
            reach = have + most * (_wan_frames(cap) - 1) / fps
            return UNREACHABLE.format(asked=asked, have=have, reach=reach, most=most, cap=(_wan_frames(cap) - 1) / fps)
    return count, frames


def plan_text(asked: float, have: float, count: int, frames: int, config: dict, most: int, cap: int) -> str:
    fps = float(config.get("fps", 24) or 24)
    segment = (frames - 1) / fps
    return PLAN.format(asked=asked, have=have, count=count, segment=segment, total=have + count * segment,
                       most=most, cap=(_wan_frames(cap) - 1) / fps)


def told_before(context: Any, source: Path, asked: float) -> bool:
    """True when this plan was already told in this chat (the call now generates it); else it is recorded as told."""
    chat = str(getattr(context, "conversation_id", "") or "")
    key = (str(source), round(float(asked), 1))
    if _TOLD.get(chat) == key:
        _TOLD.pop(chat, None)
        return True
    _TOLD[chat] = key
    return False


__all__ = ["PLAN", "UNREACHABLE", "plan", "plan_text", "told_before"]
