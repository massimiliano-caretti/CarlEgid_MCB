"""
Readable descriptions (inspect_file, summarize_document, the audio_file tool) and one-line summaries (uploads) of
audio files, playlists, cue sheets and tracker modules.
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.audio.tags import COMMON_KEYS, AudioInfo

MAX_LYRICS_CHARS = 1500
MAX_VALUE_CHARS = 300


def duration_text(seconds: float | None) -> str:
    if seconds is None:
        return "unknown length"
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _clip(text: str, limit: int = MAX_VALUE_CHARS) -> str:
    text = " ".join(str(text).split()) if limit <= MAX_VALUE_CHARS else str(text)
    return text if len(text) <= limit else text[:limit] + "..."


def stream_line(info: AudioInfo) -> str:
    parts = [info.format]
    if info.codec and info.codec.lower() not in info.format.lower():
        parts.append(info.codec)
    parts.append(("about " if info.estimated else "") + duration_text(info.duration_s))
    if info.sample_rate:
        parts.append(f"{info.sample_rate} Hz")
    if info.channels:
        parts.append({1: "mono", 2: "stereo"}.get(info.channels, f"{info.channels} channels"))
    if info.bits:
        parts.append(f"{info.bits} bit")
    if info.bitrate_kbps:
        parts.append(f"{info.bitrate_kbps} kbit/s")
    return ", ".join(parts)


def describe_audio(info: AudioInfo, size: int | None = None) -> str:
    from engine.formats.audio.id3 import PIC_TYPES
    from engine.formats.audio.tags import image_size

    lines = [f"Audio file {info.path.name}: {stream_line(info)}" + (f", {size / 1048576:.1f} MB" if size else "")]
    lines.append(f"Tags ({', '.join(info.tag_formats) or 'none'}; read by {info.backend}):")
    shown = False
    for key in COMMON_KEYS:
        if key == "lyrics" or key not in info.tags:
            continue
        lines.append(f"  {key}: {_clip('; '.join(info.tags[key]))}")
        shown = True
    others = [key for key in info.tags if key not in COMMON_KEYS]
    for key in others[:30]:
        lines.append(f"  {key}: {_clip('; '.join(info.tags[key]))}")
        shown = True
    if len(others) > 30:
        lines.append(f"  ... {len(others) - 30} more fields")
    if not shown:
        lines.append("  (no tags)")
    if info.tags.get("lyrics"):
        lyrics = "\n".join(info.tags["lyrics"])
        lines.append(f"Lyrics ({len(lyrics)} characters):\n{_clip(lyrics, MAX_LYRICS_CHARS)}")
    for picture in info.pictures[:5]:
        width, height = image_size(picture.data)
        dims = f"{width}x{height}, " if width else ""
        kind = PIC_TYPES.get(picture.type, f"type {picture.type}")
        lines.append(f"Picture: {kind}, {picture.mime}, {dims}{len(picture.data) // 1024} KB"
                     + (f", \"{_clip(picture.description, 80)}\"" if picture.description else ""))
    for note in info.notes[:10]:
        lines.append(f"Note: {note}")
    return "\n".join(lines)


def short_audio(info: AudioInfo) -> str:
    """One line: format, length, artist - title (album)."""
    title = (info.tags.get("title") or [""])[0]
    artist = (info.tags.get("artist") or [""])[0]
    album = (info.tags.get("album") or [""])[0]
    label = " - ".join(part for part in (artist, title) if part)
    text = f"{info.format}, {('about ' if info.estimated else '') + duration_text(info.duration_s)}"
    if label:
        text += f": {_clip(label, 120)}"
    if album:
        text += f" ({_clip(album, 80)})"
    if info.pictures:
        text += ", with cover"
    return text


# ---------------------------------------------------------------------------
# Playlists
# ---------------------------------------------------------------------------

def describe_playlist(playlist, path: Path, max_listed: int = 100) -> str:
    from engine.formats.audio.playlists import format_cue_time, local_path

    folder = path.parent
    lines = [f"{playlist.kind} {path.name}: {len(playlist.entries)} " +
             ("tracks" if playlist.kind == "cue sheet" else "entries")]
    if playlist.title:
        lines.append(f"Title: {playlist.title}")
    if playlist.performer:
        lines.append(f"Performer: {playlist.performer}")
    for key, value in list(playlist.remarks.items())[:12]:
        lines.append(f"{key}: {_clip(value)}")
    if playlist.files:
        states = []
        for name in playlist.files[:20]:
            target = local_path(name, folder)
            states.append(f"{name}" + ("" if target is None or target.is_file() else " (not found)"))
        lines.append("Files: " + "; ".join(states))
    total = sum(e.duration_s for e in playlist.entries if e.duration_s is not None)
    known = sum(1 for e in playlist.entries if e.duration_s is not None)
    if known:
        lines.append(f"Total length: {duration_text(total)}" + ("" if known == len(playlist.entries) else
                                                                 f" ({known} of {len(playlist.entries)} entries known)"))
    missing = urls = 0
    for number, entry in enumerate(playlist.entries, 1):
        target = local_path(entry.location, folder)
        state = ""
        if entry.is_url and not entry.location.lower().startswith("file://"):
            urls += 1
        elif target is not None and playlist.kind != "cue sheet" and not target.exists():
            missing += 1
            state = " (not found)"
        if number > max_listed:
            continue
        label = " - ".join(part for part in (entry.artist, entry.title) if part)
        if playlist.kind == "cue sheet":
            start = format_cue_time(entry.start_s) if entry.start_s is not None else "?"
            extra = "".join(f", {k} {v}" for k, v in entry.extra.items() if k in ("ISRC", "PREGAP", "FLAGS", "TYPE"))
            lines.append(f"  {entry.number or number:02d}. {label or '(untitled)'} - starts {start}, "
                         f"{duration_text(entry.duration_s)}{extra}")
        else:
            lines.append(f"  {number}. {label + ' | ' if label else ''}{_clip(entry.location, 200)}"
                         + (f" ({duration_text(entry.duration_s)})" if entry.duration_s is not None else "") + state)
    if len(playlist.entries) > max_listed:
        lines.append(f"  ... {len(playlist.entries) - max_listed} more")
    if missing:
        lines.append(f"{missing} local entries not found (relative paths are taken from the playlist's folder).")
    if urls:
        lines.append(f"{urls} entries are URLs (not opened).")
    for note in playlist.notes:
        lines.append(f"Note: {note}")
    return "\n".join(lines)


def short_playlist(playlist) -> str:
    total = sum(e.duration_s for e in playlist.entries if e.duration_s is not None)
    noun = "tracks" if playlist.kind == "cue sheet" else "entries"
    text = f"{playlist.kind}, {len(playlist.entries)} {noun}"
    if total:
        text += f", {duration_text(total)}"
    label = " - ".join(part for part in (playlist.performer, playlist.title) if part)
    return text + (f": {_clip(label, 120)}" if label else "")


# ---------------------------------------------------------------------------
# Tracker modules
# ---------------------------------------------------------------------------

def describe_module(module, path: Path, max_listed: int = 64) -> str:
    lines = [f"{module.format} {path.name}" + (f": \"{module.title}\"" if module.title else "")]
    lines.append(f"Tracker: {module.tracker}; {module.channels} channels; song length {len(module.orders)} orders; "
                 f"{module.patterns} patterns ({sum(module.rows)} rows, {module.notes} notes)")
    lines.append(f"Initial speed {module.initial_speed}, tempo {module.initial_tempo} BPM"
                 + ("" if module.linear_frequencies is None else
                    f", {'linear' if module.linear_frequencies else 'Amiga'} frequency table"))
    if module.duration_s is not None:
        lines.append(f"Estimated playing time: {duration_text(module.duration_s)}"
                     + (" (then the song loops back)" if module.loops else "")
                     + " - speed / tempo changes, jumps and breaks followed; pattern loops and delays are not")
    lines.append("Order list: " + " ".join(str(o) for o in module.orders[:128])
                 + (" ..." if len(module.orders) > 128 else ""))
    if module.instruments:
        lines.append(f"Instruments ({len(module.instruments)}):")
        for item in module.instruments[:max_listed]:
            lines.append(f"  {item.number:3d}. {item.name or '(no name)'}"
                         + (f" - {item.samples} samples" if item.samples else ""))
        if len(module.instruments) > max_listed:
            lines.append(f"  ... {len(module.instruments) - max_listed} more")
    used = [s for s in module.samples if s.name or s.length]
    if used:
        lines.append(f"Samples ({len(used)} of {len(module.samples)} slots used):")
        for sample in used[:max_listed]:
            details = []
            if sample.length:
                details.append(f"{sample.length} frames, {sample.bits} bit")
            if sample.loop:
                details.append("looped")
            if sample.rate_hz:
                details.append(f"C-5 {sample.rate_hz} Hz")
            if sample.volume is not None:
                details.append(f"volume {sample.volume}")
            lines.append(f"  {sample.number:3d}. {sample.name or sample.filename or '(no name)'}"
                         + (f" - {', '.join(details)}" if details else ""))
        if len(used) > max_listed:
            lines.append(f"  ... {len(used) - max_listed} more")
    if module.message:
        lines.append(f"Song message:\n{_clip(module.message, 2000)}")
    for remark in module.remarks:
        lines.append(f"Note: {remark}")
    return "\n".join(lines)


def short_module(module) -> str:
    text = f"{module.format}, {module.channels} channels, {len(module.orders)} orders, {module.patterns} patterns"
    if module.duration_s is not None:
        text += f", about {duration_text(module.duration_s)}"
    return text + (f": \"{_clip(module.title, 80)}\"" if module.title else "")
