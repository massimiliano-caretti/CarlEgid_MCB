"""EDL CMX3600: written and read back."""

from __future__ import annotations

import re

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.timecode import parse_rate, tc_to_frames
from engine.domains.arts.film.timeline.model import EDL_EVENT, Clip, Timeline, _clip_name, _tc

# --------------------------------------------------------------------------- #
# EDL CMX3600
# --------------------------------------------------------------------------- #

def _reel(clip: Clip) -> str:
    if clip.reel:
        return re.sub(r"[^A-Za-z0-9_]", "", clip.reel)[:8] or "AX"
    return "AX"


def write_edl(timeline: Timeline) -> str:
    lines = [f"TITLE: {timeline.name[:70]}", f"FCM: {'DROP FRAME' if timeline.drop else 'NON-DROP FRAME'}", ""]
    event = 0
    for track in timeline.tracks():
        for clip in timeline.on(track):
            event += 1
            if event > 999:
                raise FilmError("a CMX3600 EDL holds at most 999 events: export FCPXML or OTIO instead")
            if clip.is_audio:
                channel = "A" if track == "A1" else ("A2" if track == "A2" else f"A{track[1:]}")
            else:
                channel = "B" if clip.audio and track == "V1" else "V"
            lines.append(f"{event:03d}  {_reel(clip):<8} {channel:<5} C        {_tc(clip.src_in, timeline)} "
                         f"{_tc(clip.src_out, timeline)} {_tc(timeline.start + clip.record_in, timeline)} "
                         f"{_tc(timeline.start + clip.record_out, timeline)}")
            lines.append(f"* FROM CLIP NAME: {_clip_name(clip)}")
            if clip.source and clip.source != _clip_name(clip):
                lines.append(f"* SOURCE FILE: {clip.source}")
            lines.append("")
    return "\n".join(lines)


def read_edl(text: str, rate) -> Timeline:
    rate = parse_rate(rate)
    timeline = Timeline(name="EDL", rate=rate)
    events: list[tuple[Clip, int]] = []
    current: Clip | None = None
    for line in text.replace("\r", "").split("\n"):
        stripped = line.strip()
        if stripped.upper().startswith("TITLE:"):
            timeline.name = stripped[6:].strip() or "EDL"
            continue
        if stripped.upper().startswith("FCM:"):
            timeline.drop = "NON" not in stripped.upper() and "DROP" in stripped.upper()
            continue
        match = EDL_EVENT.match(line)
        if match:
            _number, reel, channel, _kind, _length, s_in, s_out, r_in, r_out = match.groups()
            drop = timeline.drop if timeline.drop and parse_rate(rate).denominator == 1001 else False
            src_in, src_out = tc_to_frames(s_in, rate, drop), tc_to_frames(s_out, rate, drop)
            rec_in = tc_to_frames(r_in, rate, drop)
            track = "V1" if channel.upper() in ("V", "B") or channel.upper().endswith("/V") else \
                ("A2" if channel.upper() == "A2" else "A1")
            current = Clip(reel, src_in, src_out, 0, track, reel=reel, audio=channel.upper() != "V")
            events.append((current, rec_in))
            continue
        if current is not None and stripped.startswith("*"):
            comment = stripped[1:].strip()
            if comment.upper().startswith("FROM CLIP NAME:"):
                current.name = comment.split(":", 1)[1].strip()
                if current.source == current.reel:
                    current.source = current.name
            elif comment.upper().startswith("SOURCE FILE:"):
                current.source = comment.split(":", 1)[1].strip()
    if not events:
        raise FilmError("no EDL events found (CMX3600 lines: event, reel, channel, C, four timecodes)")
    timeline.start = min(r for _c, r in events)
    for clip, record_in in events:
        clip.record_in = record_in - timeline.start
        timeline.clips.append(clip)
    return timeline
