"""_TuneReader's music lines: notes, rests, chords, tuplets, broken rhythms, overlays, bars and endings."""

from __future__ import annotations

import re
from fractions import Fraction

from engine.formats.notation.model import (
    Note, midi_pitch,
)

from engine.formats.notation.abc.common import (
    BAR,
    DECORATION_CHARS,
    ENDING,
    INLINE_FIELD,
    MULTI_REST,
    NOTE,
    REST,
    TUPLET,
    _length,
)


class _MusicLine:
    """The music-line methods of _TuneReader (read.py), which holds the state they use."""

    def music(self, line: str) -> None:
        voice = self.ensure_voice()
        voice.lyric_verse = 0
        text = line.split("%")[0] if "%" in line and "\\%" not in line else line
        i, size = 0, len(text)
        while i < size:
            char = text[i]
            voice = self.current
            if char in " \t\\`y":
                i += 1
            elif char == '"':
                end = text.find('"', i + 1)
                if end > i + 1:
                    self.quoted(text[i + 1:end])
                i = size if end < 0 else end + 1
            elif char == "!":
                end = text.find("!", i + 1)
                i = size if end < 0 else end + 1
            elif char == "+" and text.find("+", i + 1) > i + 1 and re.match(r"\+[A-Za-z]", text[i:i + 2]):
                i = text.find("+", i + 1) + 1
            elif char == "{":
                end = text.find("}", i + 1)
                i = size if end < 0 else end + 1
            elif char == "[":
                inline = INLINE_FIELD.match(text, i)
                if inline:
                    self.inline_field(inline.group(1), inline.group(2))
                    i = inline.end()
                elif i + 1 < size and text[i + 1] == "|":
                    i = self.bar(text, i)
                elif i + 1 < size and text[i + 1].isdigit():
                    match = ENDING.match(text, i)
                    self.ending(match.group(1))
                    i = match.end()
                else:
                    i = self.chord(text, i)
            elif char in "|:":
                i = self.bar(text, i)
            elif char == "(":
                match = TUPLET.match(text, i)
                if match:
                    self.start_tuplet(match)
                    i = match.end()
                else:
                    i += 1                      # slur start
            elif char == ")":
                i += 1
            elif char == "-":
                if voice.last and voice.last[0] is not None:
                    note = voice.last[0]
                    note.ties = note.pitches
                i += 1
            elif char in "<>":
                count = 1
                while i + count < size and text[i + count] == char:
                    count += 1
                self.broken_rhythm(char, count)
                i += count
            elif char == "&":
                self.overlay()
                i += 1
            elif char in "zx":
                match = REST.match(text, i)
                self.rest(_length(match.group(2), match.group(3), match.group(4)))
                i = match.end()
            elif char in "ZX":
                match = MULTI_REST.match(text, i)
                count = int(match.group(2) or 1)
                for number in range(min(count, 1000)):
                    self.rest_measure()
                    if number < count - 1:
                        self.close_measure()
                i = match.end()
            else:
                match = NOTE.match(text, i)
                if match:
                    self.note([self.pitch(match)], _length(match.group(4), match.group(5), match.group(6)))
                    i = match.end()
                else:
                    if char not in DECORATION_CHARS:
                        self.warn(f"ABC: character '{char}' not understood (skipped)")
                    i += 1

    def quoted(self, text: str) -> None:
        """A chord symbol before the next note ("Am7", "C/E"); annotations (^ _ < > @ first) are left out."""
        if text[:1] in ("^", "_", "<", ">", "@"):
            return
        voice = self.current
        self.builder.chord_symbol(voice.part, voice.measure, voice.position - voice.measure_start, text)

    def inline_field(self, letter: str, value: str) -> None:
        if letter in "KLMQV":
            self.field(letter, value.strip(), header=False)

    def pitch(self, match: re.Match) -> int:
        voice = self.current
        accidental, letter, marks = match.group(1), match.group(2), match.group(3)
        step = letter.upper()
        octave = (4 if letter.isupper() else 5) + marks.count("'") - marks.count(",")
        if accidental:
            alter = {"^": 1, "^^": 2, "_": -1, "__": -2, "=": 0}[accidental]
            voice.accidentals[(step, octave)] = alter
        else:
            alter = voice.accidentals.get((step, octave), voice.key.get(step, 0))
        return max(0, min(127, midi_pitch(step, alter, octave)))

    def length_of(self, multiplier: Fraction) -> Fraction:
        voice = self.current
        length = (self.unit or Fraction(1, 8)) * 4 * multiplier
        if voice.broken is not None:
            length *= voice.broken
            voice.broken = None
        if voice.tuplet:
            left, factor = voice.tuplet
            length *= factor
            voice.tuplet = (left - 1, factor) if left > 1 else None
        return length

    def note(self, pitches: list[int], multiplier: Fraction, tied: tuple[int, ...] = ()) -> None:
        voice = self.current
        length = self.length_of(multiplier)
        offset = voice.position - voice.measure_start
        note = Note(offset, length, tuple(sorted(set(pitches))), voice.voice_number, tied)
        self.builder.note(voice.part, voice.measure, offset, note)
        voice.lyric_queue.append(note)
        voice.last = (note, offset, length)
        voice.position += length
        voice.content = True

    def rest(self, multiplier: Fraction) -> None:
        voice = self.current
        length = self.length_of(multiplier)
        offset = voice.position - voice.measure_start
        voice.position += length
        self.builder.reach(voice.measure, voice.position - voice.measure_start)
        voice.last = (None, offset, length)
        voice.content = True

    def rest_measure(self) -> None:
        voice = self.current
        length = self.builder.measure(voice.measure).nominal
        voice.position = voice.measure_start + length
        self.builder.reach(voice.measure, length)
        voice.content = True

    def chord(self, text: str, i: int) -> int:
        end = text.find("]", i + 1)
        if end < 0:
            self.warn("ABC: a chord '[' is not closed")
            return len(text)
        inside = text[i + 1:end]
        pitches, ties, first_length = [], [], None
        for match in NOTE.finditer(inside):
            pitch = self.pitch(match)
            pitches.append(pitch)
            if first_length is None:
                first_length = _length(match.group(4), match.group(5), match.group(6))
            if inside[match.end():match.end() + 1] == "-":
                ties.append(pitch)
        after = re.compile(r"(\d*)(/*)(\d*)").match(text, end + 1)
        if pitches:
            outer = _length(after.group(1), after.group(2), after.group(3))
            self.note(pitches, (first_length or Fraction(1)) * outer, tuple(ties))
        return after.end()

    def start_tuplet(self, match: re.Match) -> None:
        p = int(match.group(1))
        if p < 2:
            return
        compound = self.meter is not None and self.meter[1] == 8 and self.meter[0] % 3 == 0 and self.meter[0] > 3
        default_q = {2: 3, 3: 2, 4: 3, 6: 2, 8: 3}.get(p, 3 if compound else 2)
        q = int(match.group(2)) if match.group(2) else default_q
        r = int(match.group(3)) if match.group(3) else p
        self.current.tuplet = (max(1, r), Fraction(q, p))

    def broken_rhythm(self, char: str, count: int) -> None:
        voice = self.current
        if not voice.last:
            return
        count = min(count, 3)                       # > >> >>> are defined; a longer run is read as >>>
        longer = 2 - Fraction(1, 2 ** count)
        shorter = Fraction(1, 2 ** count)
        first, second = (longer, shorter) if char == ">" else (shorter, longer)
        note, offset, length = voice.last
        new_length = length * first
        if note is not None:
            note.duration = new_length
        voice.position = voice.measure_start + offset + new_length
        self.builder.reach(voice.measure, offset + new_length)
        voice.last = (note, offset, new_length)
        voice.broken = second

    def overlay(self) -> None:
        voice = self.current
        if voice.overlay_return is None:
            voice.overlay_return = voice.position
        voice.position = voice.measure_start
        voice.voice_number += 1

    def close_measure(self) -> None:
        voice = self.current
        if voice.overlay_return is not None:
            voice.position = max(voice.position, voice.overlay_return)
            voice.overlay_return = None
            voice.voice_number = voice.base_voice
        self.builder.reach(voice.measure, voice.position - voice.measure_start)
        voice.measure += 1
        voice.measure_start = voice.position
        voice.accidentals = {}
        voice.content = False
        measure = self.builder.measure(voice.measure)
        if voice.ending and self.primary:
            measure.endings = voice.ending

    def bar(self, text: str, i: int) -> int:
        match = BAR.match(text, i)
        left, bar, right = match.group(1), match.group(2), match.group(3)
        if not bar and len(left) + len(right) < 2:
            return i + 1
        end = match.end()
        voice = self.current
        if not bar and left:                      # "::" = end and start of a repeat
            left, right = left[:len(left) // 2] or ":", left[len(left) // 2:] or ":"
        closing = voice.content or voice.position > voice.measure_start
        thick = bar in ("||", "|]", "[|")
        if closing:
            closed = self.builder.measure(voice.measure)
            if left and self.primary:
                closed.repeat_end = len(left) + 1
            if (left or thick) and voice.ending:
                voice.ending = ()
            self.close_measure()
        elif left and self.primary and voice.measure > 0:
            self.builder.measure(voice.measure - 1).repeat_end = len(left) + 1
        if right and self.primary:
            self.builder.measure(voice.measure).repeat_start = True
            voice.ending = ()
            self.builder.measure(voice.measure).endings = ()
        ending = ENDING.match(text, end) if end < len(text) and (text[end].isdigit() or
                                                                 (text[end] == "[" and text[end + 1:end + 2].isdigit())) else None
        if ending:
            self.ending(ending.group(1))
            end = ending.end()
        return end

    def ending(self, numbers_text: str) -> None:
        numbers: list[int] = []
        for piece in re.split(r"\s*,\s*", numbers_text):
            if "-" in piece:
                low, _, high = piece.partition("-")
                if low.strip().isdigit() and high.strip().isdigit():
                    numbers += list(range(int(low), min(int(high), int(low) + 20) + 1))
            elif piece.strip().isdigit():
                numbers.append(int(piece))
        voice = self.current
        if self.primary and numbers:
            voice.ending = tuple(numbers)
            self.builder.measure(voice.measure).endings = voice.ending
