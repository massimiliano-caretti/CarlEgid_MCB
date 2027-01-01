"""
Guitar Pro 3, 4 and 5 files (.gp3, .gp4, .gp5): the binary format, read with the standard library.

Layout (little-endian; strings are a length byte or a 32-bit length followed by the bytes, in the file's 8-bit
encoding):
  - version string ("FICHIER GUITAR PRO v3.00" / v4.0x / v5.00 / v5.10), song information (title, subtitle,
    artist, album, words, [music, GP5], copyright, tab author, instructions, notice lines), [GP4+: lyrics], [GP5:
    RSE master effect, page setup, tempo name], tempo, key, the 64 MIDI channels (program, volume, pan...), [GP5:
    musical directions, master reverb], the number of measures and of tracks;
  - measure headers: a flag byte announcing the time signature, repeat start / end, alternative endings, a marker
    (name and colour), the key signature; [GP5: beam groups, triplet feel];
  - tracks: flags (drums), name, strings and their tuning (string 1 = the highest), MIDI port and channel, frets,
    capo, colour; [GP5: display flags, RSE settings];
  - for every measure, for every track, one voice (GP3/4) or two voices (GP5) of beats. A beat has a flag byte:
    status (rest / empty), duration (whole... 64th, dotted, tuplets), a chord diagram, a text, beat effects, a mix
    table change (instrument, volume, pan, tempo...), then a byte with one bit per string carrying a note: note
    type (normal / tied / dead), dynamics, fret, fingering, [GP5: duration percentage], note effects (bends, grace
    notes, slides, harmonics, trills...). Everything that only changes how a note is ornamented is read and skipped;
    what makes a score is kept: fret -> pitch (open string + capo + fret; a drum track's "fret" is the drum note),
    ties continue the previous note of the string, dead notes are left out, tempo changes of the mix table.

The GP5 track block and measure headers differ slightly between the published descriptions of the format: the
reader tries the known layouts and keeps the first that reads the whole file consistently.

Untrusted input: every count is bounded (measures, tracks, beats, notes, string lengths), a read past the end
stops with TabError, nothing is executed.
"""

from __future__ import annotations

import re
import struct
from fractions import Fraction

from engine.formats.musician_files.tabfile import TabError, TabFile, beats_of
from engine.formats.notation.model import NotationError, Note, Part, ScoreBuilder

GP_SUFFIXES = (".gp3", ".gp4", ".gp5")
MAX_MEASURES = 10_000
MAX_TRACKS = 128
MAX_BEATS = 512                            # beats in one voice of one measure
MAX_POINTS = 64                            # points of a bend
TUPLETS = {3: (3, 2), 5: (5, 4), 6: (6, 4), 7: (7, 4), 9: (9, 8), 10: (10, 8), 11: (11, 8), 12: (12, 8), 13: (13, 8)}
DEFAULT_VELOCITY = 95                      # forte
VERSION_RE = re.compile(r"(?:FICHIER|CLIPBOARD) GUITAR PRO [vL]?(\d)\.(\d+)")


class _Reader:
    def __init__(self, data: bytes, encoding: str = "cp1252"):
        self.data = data
        self.pos = 0
        self.encoding = encoding

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.data):
            raise TabError(f"the file ends early (reading {count} bytes at offset {self.pos:,})")
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def skip(self, count: int) -> None:
        self.take(count)

    def u8(self) -> int:
        return self.take(1)[0]

    def i8(self) -> int:
        return struct.unpack("<b", self.take(1))[0]

    def bool(self) -> bool:
        return self.u8() != 0

    def short(self) -> int:
        return struct.unpack("<h", self.take(2))[0]

    def int(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def count(self, limit: int, what: str) -> int:
        value = self.int()
        if not 0 <= value <= limit:
            raise TabError(f"implausible number of {what} ({value}) at offset {self.pos - 4:,}")
        return value

    def _text(self, raw: bytes) -> str:
        return raw.decode(self.encoding, errors="replace").replace("\x00", "")

    def byte_size_string(self, size: int) -> str:
        length = self.u8()
        raw = self.take(size)
        return self._text(raw[:min(length, size)])

    def int_size_string(self) -> str:
        length = self.count(1_000_000, "characters")
        return self._text(self.take(length))

    def int_byte_size_string(self) -> str:
        total = self.count(1_000_000, "characters")
        if total == 0:
            return ""
        length = self.u8()
        raw = self.take(total - 1)
        return self._text(raw[:length])


def gp_version(data: bytes) -> tuple[int, int] | None:
    if len(data) < 31:
        return None
    length = data[0]
    text = data[1:1 + min(30, length)].decode("latin-1", errors="replace")
    match = VERSION_RE.match(text)
    return (int(match.group(1)), int(match.group(2))) if match else None


def is_gp_bytes(head: bytes) -> bool:
    version = gp_version(head)
    return version is not None and 3 <= version[0] <= 5


class _Layout:
    """The GP5 layout variant being tried (see the module docstring)."""

    def __init__(self, header_gap: bool = True, track_tail: int = 0):
        self.header_gap = header_gap
        self.track_tail = track_tail


def read_gp(data: bytes, max_notes: int = 200_000) -> TabFile:
    version = gp_version(data)
    if version is None or not 3 <= version[0] <= 5:
        raise TabError("not a Guitar Pro 3-5 file (the version string is missing or unknown; .gpx / .gp are Guitar Pro 6 / 7)")
    if version[0] < 5:
        return _Parser(data, version, _Layout(), max_notes).parse()
    errors = []
    for layout in (_Layout(True, 0), _Layout(True, 3), _Layout(False, 0), _Layout(False, 3)):
        try:
            return _Parser(data, version, layout, max_notes).parse()
        except (TabError, NotationError) as exc:
            errors.append(str(exc))
    raise TabError(errors[0])


class _Parser:
    def __init__(self, data: bytes, version: tuple[int, int], layout: _Layout, max_notes: int):
        self.r = _Reader(data)
        self.major, self.minor = version
        self.layout = layout
        self.gp5 = self.major == 5
        self.v500 = self.gp5 and self.minor == 0                # 5.00 (5.10 and later read a few more fields)
        self.builder = ScoreBuilder(f"Guitar Pro {self.major}", max_notes)
        self.markers: list[tuple[str, str]] = []
        self.warnings: list[str] = []

    # -- song --------------------------------------------------------------

    def parse(self) -> TabFile:
        r = self.r
        version_text = r.byte_size_string(30)
        names = ["title", "subtitle", "artist", "album", "words"] + (["music"] if self.gp5 else []) + \
            ["copyright", "tab", "instructions"]
        info = {name: r.int_byte_size_string() for name in names}
        notice = [r.int_byte_size_string() for _ in range(r.count(1000, "notice lines"))]
        if not self.gp5:
            r.bool()                                            # triplet feel
        lyrics = ""
        if self.major >= 4:
            r.int()                                             # the track the lyrics belong to
            texts = []
            for _ in range(5):
                r.int()                                         # starting measure
                texts.append(r.int_size_string())
            lyrics = "\n".join(t for t in texts if t.strip())
        if self.gp5:
            if not self.v500:
                r.int()
                r.int()
                r.skip(11)                                      # RSE master effect: volume, ?, equalizer
            r.skip(4 * 2 + 4 * 4 + 4 + 2)                       # page size, margins, proportion, header flags
            for _ in range(10):
                r.int_byte_size_string()                        # page header / footer templates
            r.int_byte_size_string()                            # tempo name
        tempo = r.int()
        if self.gp5 and not self.v500:
            r.bool()                                            # hide tempo
        key = r.i8() if self.gp5 else r.int()
        if self.major >= 4:
            if self.gp5:
                r.int()                                         # octave
            else:
                r.i8()
        channels = [self._channel() for _ in range(64)]
        if self.gp5:
            r.skip(19 * 2)                                      # musical directions (coda, segno...)
            r.int()                                             # master reverb
        measure_count = r.count(MAX_MEASURES, "measures")
        track_count = r.count(MAX_TRACKS, "tracks")
        if not measure_count or not track_count:
            raise TabError("the file has no measures or no tracks")
        headers = self._headers(measure_count, key)
        tracks = [self._track(number, channels) for number in range(track_count)]
        if self.gp5:
            r.skip(2 if self.v500 else 1)
        self._measures(headers, tracks, tempo)
        score = self.builder.finish()
        score.title = info.get("title", "").strip()
        score.composer = (info.get("music") or info.get("words") or "").strip()
        score.warnings += self.warnings
        details = {k: v.strip() for k, v in info.items() if k != "title" and v.strip()}
        if notice:
            details["notice"] = " ".join(n.strip() for n in notice if n.strip())[:300]
        return TabFile(score, f"Guitar Pro {self.major}", version_text.split()[-1] if version_text else "", details,
                       self.markers, lyrics)

    def _channel(self) -> dict:
        r = self.r
        program = r.int()
        volume, pan = r.i8(), r.i8()
        r.skip(4 + 2)                                           # chorus, reverb, phaser, tremolo, 2 unused
        return {"program": max(0, min(127, program)), "volume": volume, "pan": pan}

    # -- measure headers -----------------------------------------------------

    def _headers(self, count: int, key: int) -> list[dict]:
        r = self.r
        headers: list[dict] = []
        time = (4, 4)
        current_key = (max(-7, min(7, key)), False)
        for index in range(count):
            if self.gp5 and index > 0 and self.layout.header_gap:
                r.skip(1)
            flags = r.u8()
            numerator, denominator = time
            if flags & 0x01:
                numerator = r.i8()
            if flags & 0x02:
                denominator = r.i8()
            if not 1 <= numerator <= 64 or denominator not in (1, 2, 4, 8, 16, 32, 64):
                raise TabError(f"measure {index + 1}: implausible time signature {numerator}/{denominator}")
            time = (numerator, denominator)
            header = {"time": time, "repeat_start": bool(flags & 0x04), "repeat_end": 0, "alternatives": 0}
            if self.gp5:
                if flags & 0x08:
                    header["repeat_end"] = max(2, r.i8())
                if flags & 0x20:
                    self._marker(index)
                if flags & 0x40:
                    current_key = (max(-7, min(7, r.i8())), r.i8() == 1)
                if flags & 0x10:
                    header["alternatives"] = r.u8()
                if flags & 0x03:
                    r.skip(4)                                   # beam groups
                if not flags & 0x10:
                    r.skip(1)
                r.u8()                                          # triplet feel
            else:
                if flags & 0x08:
                    header["repeat_end"] = max(2, r.i8() + 1)
                if flags & 0x10:
                    value = r.u8()
                    existing = 0
                    for previous in reversed(headers):
                        if previous["repeat_start"]:
                            break
                        existing |= previous["alternatives"]
                    header["alternatives"] = (((1 << min(value, 8)) - 1) ^ existing) & 0xFF
                if flags & 0x20:
                    self._marker(index)
                if flags & 0x40:
                    current_key = (max(-7, min(7, r.i8())), r.i8() == 1)
            header["key"] = current_key
            headers.append(header)
            measure = self.builder.measure(index)
            measure.time = time
            measure.key = current_key
            measure.repeat_start = header["repeat_start"]
            measure.repeat_end = header["repeat_end"]
            measure.endings = tuple(bit + 1 for bit in range(8) if header["alternatives"] & (1 << bit))
        return headers

    def _marker(self, index: int) -> None:
        name = self.r.int_byte_size_string()
        self.r.skip(4)                                          # colour
        if name.strip():
            self.markers.append((str(index + 1), name.strip()[:120]))

    # -- tracks --------------------------------------------------------------

    def _track(self, number: int, channels: list[dict]) -> dict:
        r = self.r
        if self.gp5 and (number == 0 or self.v500):
            r.skip(1)
        flags = r.u8()
        name = r.byte_size_string(40).strip() or f"Track {number + 1}"
        strings = r.count(7, "strings")
        tuning_high_first = [r.int() for _ in range(7)][:strings]
        r.int()                                                 # MIDI port
        channel = r.int() - 1
        r.int()                                                 # effects channel
        r.int()                                                 # frets
        capo = r.int()
        r.skip(4)                                               # colour
        if self.gp5:
            r.skip(2 + 1 + 1 + 1 + 12 + 12)                     # display flags, auto accent, bank, humanize, RSE
            r.skip(4 + 4 + 4)                                   # RSE instrument, unknown, sound bank
            r.skip(3 if self.v500 else 4)                       # RSE effect number
            r.skip(self.layout.track_tail)
            if not self.v500:
                r.skip(4)                                       # equalizer
                r.int_byte_size_string()                        # RSE effect
                r.int_byte_size_string()                        # RSE effect category
        drums = bool(flags & 0x01) or channel == 9
        if any(not 0 <= p <= 127 for p in tuning_high_first):
            raise TabError(f"track {number + 1}: implausible tuning {tuning_high_first}")
        program = channels[channel]["program"] if 0 <= channel < 64 else 0
        tuning = () if drums else tuple(reversed(tuning_high_first))
        part = Part(name[:80], program, drums, instrument="Drums" if drums else "", tuning=tuning,
                    capo=max(0, min(24, capo)) if not drums else 0)
        from engine.formats.midi.theory import program_name
        if not drums:
            part.instrument = program_name(program)
        index = self.builder.add_part(part)
        return {"part": index, "strings": strings, "tuning": tuning_high_first, "drums": drums, "capo": part.capo}

    # -- measures and beats --------------------------------------------------

    def _measures(self, headers: list[dict], tracks: list[dict], tempo: int) -> None:
        if 10 <= tempo <= 1000:
            self.builder.measure(0).tempos.append((Fraction(0), float(tempo)))
        voices = 2 if self.gp5 else 1
        for index, _ in enumerate(headers):
            for track in tracks:
                for voice in range(voices):
                    self._voice(index, track, voice + 1)
                if self.gp5:
                    self.r.u8()                                 # line break

    def _voice(self, measure: int, track: dict, voice: int) -> None:
        r = self.r
        offset = Fraction(0)
        last = track.setdefault("last", {})
        for _ in range(r.count(MAX_BEATS, "beats")):
            flags = r.u8()
            status = r.u8() if flags & 0x40 else 1
            value_code = r.i8()
            if not -2 <= value_code <= 6:
                raise TabError(f"measure {measure + 1}: implausible note value {value_code}")
            tuplet = None
            if flags & 0x20:
                tuplet = TUPLETS.get(r.int())
            duration = beats_of(1 << (value_code + 2), bool(flags & 0x01), tuplet=tuplet)
            if flags & 0x02:
                self._chord_diagram()
            if flags & 0x04:
                r.int_byte_size_string()                        # beat text
            if flags & 0x08:
                self._beat_effects()
            if flags & 0x10:
                bpm = self._mix_table()
                if bpm is not None and 10 <= bpm <= 1000:
                    self.builder.measure(measure).tempos.append((offset, float(bpm)))
            string_flags = r.u8()
            pitches: list[tuple[int, int, int]] = []
            ties: list[int] = []
            velocity = 0
            for string in range(1, track["strings"] + 1):
                if string_flags & (1 << (7 - string)):
                    note = self._note()
                    velocity = max(velocity, note["velocity"])
                    if note["type"] == 3:
                        continue                                # dead (muted) note: a percussive click, no pitch
                    fret = note["fret"]
                    if note["type"] == 2:                       # tied: the previous note of this string goes on
                        previous = last.get((voice, string))
                        if previous is None:
                            continue
                        previous_note, pitch, fret = previous
                        previous_note.ties = tuple(sorted(set(previous_note.ties) | {pitch}))
                        ties.append(pitch)
                    elif track["drums"]:
                        pitch = fret
                    else:
                        pitch = track["tuning"][string - 1] + track["capo"] + fret
                    if 0 <= pitch <= 127 and 0 <= fret <= 99:
                        pitches.append((pitch, string, fret))
            if self.gp5:
                if r.short() & 0x0800:
                    r.u8()
            if status == 0:
                continue                                        # an empty beat takes no time
            self.builder.reach(measure, offset + duration)
            if status != 2 and pitches:
                made = Note(offset, duration, tuple(sorted({p for p, _, _ in pitches})), voice,
                            velocity=velocity or DEFAULT_VELOCITY,
                            frets=() if track["drums"] else tuple(pitches))
                self.builder.note(track["part"], measure, offset, made)
                for pitch, string, fret in pitches:
                    last[(voice, string)] = (made, pitch, fret)
            offset += duration

    def _note(self) -> dict:
        r = self.r
        flags = r.u8()
        kind = r.u8() if flags & 0x20 else 1
        if not self.gp5 and flags & 0x01:
            r.skip(2)                                           # time-independent duration, tuplet
        velocity = DEFAULT_VELOCITY
        if flags & 0x10:
            dynamic = r.i8()
            velocity = max(1, min(127, 15 + 16 * dynamic - 16))
        fret = r.i8() if flags & 0x20 else 0
        if flags & 0x80:
            r.skip(2)                                           # left / right hand fingering
        if self.gp5:
            if flags & 0x01:
                r.skip(8)                                       # duration percentage (a double)
            r.u8()                                              # flags 2 (swapped accidentals)
        if flags & 0x08:
            self._note_effects()
        return {"type": kind, "fret": fret, "velocity": velocity}

    def _bend(self) -> None:
        r = self.r
        r.i8()
        r.int()
        points = r.count(MAX_POINTS, "bend points")
        r.skip(points * 9)

    def _note_effects(self) -> None:
        r = self.r
        if self.major == 3:
            flags = r.u8()
            if flags & 0x01:
                self._bend()
            if flags & 0x10:
                r.skip(4)                                       # grace note
            return
        flags1, flags2 = r.u8(), r.u8()
        if flags1 & 0x01:
            self._bend()
        if flags1 & 0x10:
            r.skip(5 if self.gp5 else 4)                        # grace note
        if flags2 & 0x04:
            r.skip(1)                                           # tremolo picking
        if flags2 & 0x08:
            r.skip(1)                                           # slide
        if flags2 & 0x10:
            kind = r.i8()                                       # harmonic
            if self.gp5 and kind == 2:
                r.skip(3)
            elif self.gp5 and kind == 3:
                r.skip(1)
        if flags2 & 0x20:
            r.skip(2)                                           # trill

    def _beat_effects(self) -> None:
        r = self.r
        if self.major == 3:
            flags = r.u8()
            if flags & 0x20:
                r.u8()
                r.int()                                         # tremolo bar or slap effect
            if flags & 0x40:
                r.skip(2)                                       # stroke
            return
        flags1, flags2 = r.u8(), r.u8()
        if flags1 & 0x20:
            r.skip(1)                                           # tapping / slapping / popping
        if flags2 & 0x04:
            self._bend()                                        # tremolo bar
        if flags1 & 0x40:
            r.skip(2)                                           # stroke
        if flags2 & 0x02:
            r.skip(1)                                           # pick stroke

    def _chord_diagram(self) -> None:
        r = self.r
        new_format = r.bool()
        if self.major == 3 and new_format:
            r.skip(124)
        elif self.major == 3 or (self.major == 4 and not new_format):
            r.int_byte_size_string()
            if r.int():
                r.skip(6 * 4)
        else:
            r.skip(106)

    def _mix_table(self) -> int | None:
        r = self.r
        r.i8()                                                  # instrument
        if self.gp5:
            r.skip(4 + 4 + 4)
            r.skip(3 if self.v500 else 4)                       # RSE instrument
            if self.v500:
                r.skip(1)
        values = [r.i8() for _ in range(6)]                     # volume, pan, chorus, reverb, phaser, tremolo
        if self.gp5:
            r.int_byte_size_string()                            # tempo name
        tempo = r.int()
        for value in values:
            if value >= 0:
                r.skip(1)
        if tempo >= 0:
            r.skip(1)
            if self.gp5 and not self.v500:
                r.skip(1)                                       # hide tempo
        if self.major >= 4:
            r.skip(1)                                           # "all tracks" flags
        if self.gp5:
            r.skip(1)                                           # wah
            if not self.v500:
                r.int_byte_size_string()
                r.int_byte_size_string()
        return tempo if tempo >= 0 else None
