"""
Playlists and cue sheets (text files, read and written without any program).

  .m3u / .m3u8   one location per line (a path relative to the playlist, an absolute path or a URL); the extended
                 form adds "#EXTM3U", "#EXTINF:<seconds>,<artist> - <title>" before an entry and "#PLAYLIST:<name>".
                 .m3u8 is UTF-8; a .m3u is read as UTF-8, else Latin-1 (old players)
  .pls           an INI file: [playlist], FileN / TitleN / LengthN, NumberOfEntries, Version=2
  .cue           a CD layout: REM / PERFORMER / TITLE / SONGWRITER / CATALOG of the album, FILE "<name>" <type>,
                 TRACK nn AUDIO with its TITLE / PERFORMER / ISRC / FLAGS and INDEX nn mm:ss:ff (75 frames a
                 second); a track's length runs to the next track's INDEX 01 (the last one to the end of the file,
                 when it is found and readable)

The entries are only described: a local entry is checked for existence relative to the playlist's folder (nothing
is opened or followed); URLs are listed as they are.
"""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.audio import AudioError

MAX_PLAYLIST_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 20000
FRAMES_PER_SECOND = 75
URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


@dataclass
class Entry:
    location: str
    title: str = ""
    artist: str = ""
    duration_s: float | None = None
    number: int | None = None        # cue: the track number
    start_s: float | None = None     # cue: INDEX 01 within its file
    file: str = ""                   # cue: the FILE the track is in
    extra: dict[str, str] = field(default_factory=dict)          # cue: ISRC, FLAGS, SONGWRITER, PREGAP...

    @property
    def is_url(self) -> bool:
        return bool(URL.match(self.location))


@dataclass
class Playlist:
    kind: str                        # "M3U", "extended M3U", "PLS", "cue sheet"
    title: str = ""
    performer: str = ""
    entries: list[Entry] = field(default_factory=list)
    files: list[str] = field(default_factory=list)               # cue: the FILE lines, in order
    remarks: dict[str, str] = field(default_factory=dict)        # cue: REM GENRE / DATE / COMMENT / DISCID...
    notes: list[str] = field(default_factory=list)


def read_text(path: Path) -> str:
    size = path.stat().st_size
    if size > MAX_PLAYLIST_BYTES:
        raise AudioError(f"playlist of {size} bytes is over the limit")
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def read_playlist(path: Path) -> Playlist:
    path = Path(path)
    text = read_text(path)
    suffix = path.suffix.lower()
    if suffix == ".pls":
        return parse_pls(text)
    if suffix == ".cue":
        return parse_cue(text)
    return parse_m3u(text)


def parse_m3u(text: str) -> Playlist:
    lines = [line.strip() for line in text.splitlines()]
    playlist = Playlist("extended M3U" if lines and lines[0].upper().startswith("#EXTM3U") else "M3U")
    pending: Entry | None = None
    for line in lines:
        if not line:
            continue
        if line.startswith("#"):
            upper = line.upper()
            if upper.startswith("#EXTINF:"):
                duration, _, label = line[8:].partition(",")
                pending = Entry("")
                try:
                    seconds = float(duration.split()[0]) if duration.strip() else -1
                    pending.duration_s = seconds if seconds >= 0 else None
                except ValueError:
                    pass
                artist, separator, title = label.partition(" - ")
                pending.artist, pending.title = (artist.strip(), title.strip()) if separator else ("", label.strip())
            elif upper.startswith("#PLAYLIST:"):
                playlist.title = line[10:].strip()
            elif upper.startswith("#EXTART:"):
                playlist.performer = line[8:].strip()
            continue
        if len(playlist.entries) >= MAX_ENTRIES:
            playlist.notes.append(f"more than {MAX_ENTRIES} entries: the rest is not listed")
            break
        entry = pending or Entry("")
        entry.location = line
        playlist.entries.append(entry)
        pending = None
    return playlist


def parse_pls(text: str) -> Playlist:
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        raise AudioError(f"damaged .pls file: {exc}") from exc
    section = next((name for name in parser.sections() if name.lower() == "playlist"), None)
    if section is None:
        raise AudioError("not a .pls playlist (no [playlist] section)")
    values = {key.lower(): value for key, value in parser.items(section)}
    numbers = sorted({int(m.group(1)) for key in values if (m := re.fullmatch(r"file(\d+)", key))})
    playlist = Playlist("PLS", title=values.get("x-carlegid-title", ""))
    for number in numbers[:MAX_ENTRIES]:
        entry = Entry(values[f"file{number}"].strip(), title=values.get(f"title{number}", "").strip())
        try:
            length = float(values.get(f"length{number}", "-1"))
            entry.duration_s = length if length >= 0 else None
        except ValueError:
            pass
        playlist.entries.append(entry)
    declared = values.get("numberofentries", "")
    if declared.isdigit() and int(declared) != len(numbers):
        playlist.notes.append(f"NumberOfEntries says {declared}, {len(numbers)} entries found")
    return playlist


def cue_time(text: str) -> float:
    match = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})", text.strip())
    if not match:
        raise AudioError(f"bad cue time {text!r} (mm:ss:ff)")
    minutes, seconds, frames = map(int, match.groups())
    return minutes * 60 + seconds + frames / FRAMES_PER_SECOND


def format_cue_time(seconds: float) -> str:
    frames = int(round(max(0.0, seconds) * FRAMES_PER_SECOND))
    return f"{frames // (60 * FRAMES_PER_SECOND):02d}:{frames // FRAMES_PER_SECOND % 60:02d}:{frames % FRAMES_PER_SECOND:02d}"


def _cue_words(line: str) -> list[str]:
    words = re.findall(r'"([^"]*)"|(\S+)', line)
    return [quoted if quoted or not bare else bare for quoted, bare in words]


def parse_cue(text: str) -> Playlist:
    playlist = Playlist("cue sheet")
    current_file = ""
    track: Entry | None = None
    for raw in text.splitlines():
        words = _cue_words(raw.strip())
        if not words:
            continue
        command = words[0].upper()
        argument = " ".join(words[1:]) if len(words) > 1 else ""
        if command == "REM" and len(words) >= 3:
            playlist.remarks[words[1].upper()] = " ".join(words[2:])
        elif command == "FILE" and len(words) >= 2:
            current_file = words[1]
            playlist.files.append(current_file)
        elif command == "TRACK" and len(words) >= 2:
            if len(playlist.entries) >= MAX_ENTRIES:
                playlist.notes.append(f"more than {MAX_ENTRIES} tracks")
                break
            try:
                number = int(words[1])
            except ValueError:
                number = len(playlist.entries) + 1
            track = Entry(current_file, number=number, file=current_file)
            if len(words) >= 3 and words[2].upper() != "AUDIO":
                track.extra["TYPE"] = words[2].upper()
            playlist.entries.append(track)
        elif command == "INDEX" and track is not None and len(words) >= 3:
            seconds = cue_time(words[2])
            if words[1] in ("01", "1"):
                track.start_s = seconds
            elif words[1] in ("00", "0"):
                track.extra["PREGAP INDEX 00"] = words[2]
        elif command in ("TITLE", "PERFORMER", "SONGWRITER"):
            if track is None:
                if command == "TITLE":
                    playlist.title = argument
                elif command == "PERFORMER":
                    playlist.performer = argument
                else:
                    playlist.remarks["SONGWRITER"] = argument
            elif command == "TITLE":
                track.title = argument
            elif command == "PERFORMER":
                track.artist = argument
            else:
                track.extra["SONGWRITER"] = argument
        elif command in ("ISRC", "FLAGS", "PREGAP", "POSTGAP") and track is not None:
            track.extra[command] = argument
        elif command in ("CATALOG", "CDTEXTFILE"):
            playlist.remarks[command] = argument
    for index, entry in enumerate(playlist.entries):
        following = playlist.entries[index + 1] if index + 1 < len(playlist.entries) else None
        if (following is not None and following.file == entry.file and following.start_s is not None
                and entry.start_s is not None):
            entry.duration_s = max(0.0, following.start_s - entry.start_s)
        if not entry.artist:
            entry.artist = playlist.performer
    if not playlist.entries:
        raise AudioError("no TRACK in the cue sheet")
    return playlist


def complete_cue_lengths(playlist: Playlist, folder: Path, duration_of) -> None:
    """The length of each file's last track, from the audio file's own duration (duration_of(path) -> seconds)."""
    for index, entry in enumerate(playlist.entries):
        following = playlist.entries[index + 1] if index + 1 < len(playlist.entries) else None
        if entry.duration_s is not None or entry.start_s is None or (following is not None and following.file == entry.file):
            continue
        path = local_path(entry.file, folder)
        if path is None or not path.is_file():
            continue
        try:
            total = duration_of(path)
        except Exception:                           # unreadable audio: the length stays unknown
            total = None
        if total:
            entry.duration_s = max(0.0, total - entry.start_s)


def local_path(location: str, folder: Path) -> Path | None:
    """The file an entry names (relative to the playlist's folder), None for URLs."""
    if not location or URL.match(location):
        if location.lower().startswith("file://"):
            from urllib.parse import unquote, urlparse

            return Path(unquote(urlparse(location).path))
        return None
    candidate = Path(location.replace("\\", "/")).expanduser()
    return candidate if candidate.is_absolute() else folder / candidate


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def write_m3u(playlist: Playlist) -> str:
    lines = ["#EXTM3U"]
    if playlist.title:
        lines.append(f"#PLAYLIST:{_one_line(playlist.title)}")
    for entry in playlist.entries:
        label = " - ".join(part for part in (entry.artist, entry.title) if part) or Path(entry.location).stem
        duration = int(round(entry.duration_s)) if entry.duration_s is not None else -1
        lines.append(f"#EXTINF:{duration},{_one_line(label)}")
        lines.append(_one_line(entry.location))
    return "\n".join(lines) + "\n"


def write_pls(playlist: Playlist) -> str:
    lines = ["[playlist]"]
    for number, entry in enumerate(playlist.entries, 1):
        lines.append(f"File{number}={_one_line(entry.location)}")
        label = " - ".join(part for part in (entry.artist, entry.title) if part)
        if label:
            lines.append(f"Title{number}={_one_line(label)}")
        lines.append(f"Length{number}={int(round(entry.duration_s)) if entry.duration_s is not None else -1}")
    lines += [f"NumberOfEntries={len(playlist.entries)}", "Version=2"]
    return "\n".join(lines) + "\n"


CUE_FILE_TYPES = {".wav": "WAVE", ".wave": "WAVE", ".aif": "AIFF", ".aiff": "AIFF", ".mp3": "MP3"}


def write_cue(playlist: Playlist) -> str:
    """
    A cue sheet: entries with start_s share their file (one FILE line per file change); entries without start_s are
    whole files, each its own FILE with INDEX 01 00:00:00.
    """
    lines = []
    for key, value in playlist.remarks.items():
        lines.append(f"REM {key} {_quote(value) if ' ' in value else value}")
    if playlist.performer:
        lines.append(f"PERFORMER {_quote(playlist.performer)}")
    if playlist.title:
        lines.append(f"TITLE {_quote(playlist.title)}")
    current = None
    for number, entry in enumerate(playlist.entries, 1):
        file_name = entry.file or entry.location
        if not file_name:
            raise AudioError(f"track {number} names no file")
        if file_name != current or entry.start_s is None:
            kind = CUE_FILE_TYPES.get(Path(file_name).suffix.lower(), "WAVE")
            lines.append(f"FILE {_quote(file_name)} {kind}")
            current = file_name
        lines.append(f"  TRACK {number:02d} AUDIO")
        if entry.title:
            lines.append(f"    TITLE {_quote(entry.title)}")
        if entry.artist and entry.artist != playlist.performer:
            lines.append(f"    PERFORMER {_quote(entry.artist)}")
        lines.append(f"    INDEX 01 {format_cue_time(entry.start_s or 0.0)}")
    return "\n".join(lines) + "\n"


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _quote(text: str) -> str:
    return '"' + _one_line(text).replace('"', "'") + '"'


WRITERS = {"m3u8": (write_m3u, ".m3u8"), "m3u": (write_m3u, ".m3u"), "pls": (write_pls, ".pls"),
           "cue": (write_cue, ".cue")}
