"""_TuneReader's header and layout: fields, directives, time, tempo, key changes, lyrics lines, staff layout."""

from __future__ import annotations

import re
from fractions import Fraction

from engine.formats.notation.lyrics import parse_verse, set_syllable
from engine.formats.notation.model import (
    Score, StaffGroup, Syllable, key_alterations,
)

from engine.formats.notation.abc.common import (
    parse_key,
    parse_meter,
    parse_tempo,
    parse_unit,
)


class _HeaderFields:
    """The header and layout methods of _TuneReader (read.py), which holds the state they use."""

    def layout_tokens(self) -> list[str]:
        return re.findall(r"[\[\]{}()|]|[^\s\[\]{}()|]+", self.score_layout)

    def merge_shared_staves(self, score: Score) -> dict[int, int]:
        """
        Voices written as separate V: parts but put on one staff by %%score parentheses ("(S A)": soprano and alto
        on one staff) become the voices 1, 2... of the first one's part, their names kept as voice names. Returns
        old part index -> new part index.
        """
        merged: dict[int, int] = {}
        tokens = self.layout_tokens()
        inside: list[str] | None = None
        for token in tokens:
            if token == "(":
                inside = []
            elif token == ")" and inside is not None:
                parts = list(dict.fromkeys(self.voices[v].part for v in inside if v in self.voices))
                parts = [p for p in parts if p not in merged]
                if len(parts) > 1:
                    target = score.parts[parts[0]]
                    target.voice_names.setdefault(1, target.name)
                    voice = max((n.voice for n in target.notes), default=1)
                    for index in parts[1:]:
                        other = score.parts[index]
                        offset = voice
                        for note in other.notes:
                            note.voice = min(4, note.voice + offset)
                        voice = max((n.voice for n in other.notes), default=offset + 1)
                        target.voice_names[offset + 1] = other.name
                        target.notes += other.notes
                        target.chords += other.chords
                        merged[index] = parts[0]
                    target.notes.sort(key=lambda n: (n.start, n.voice, n.pitches))
                    target.chords.sort(key=lambda c: c.start)
                    names = [target.voice_names[k] for k in sorted(target.voice_names)]
                    target.name = "/".join(names)
                    if len({score.parts[i].clef for i in parts}) > 1:
                        target.clef = ""            # tenor (treble-8) and bass on one staff: the clef by range
                inside = None
            elif inside is not None and token not in ("[", "]", "{", "}", "|"):
                inside.append(token)
        mapping: dict[int, int] = {}
        kept = [i for i in range(len(score.parts)) if i not in merged]
        for new, old in enumerate(kept):
            mapping[old] = new
        for old, target in merged.items():
            mapping[old] = mapping[target]
        score.parts = [score.parts[i] for i in kept]
        return mapping

    def layout_groups(self, moved: dict[int, int] | None = None) -> list[StaffGroup]:
        """The [ ] brackets and { } braces of %%score, as ranges of the parts their voices belong to."""
        moved = moved or {}
        groups: list[StaffGroup] = []
        stack: list[tuple[str, list[int]]] = []
        for token in self.layout_tokens():
            if token in ("[", "{"):
                stack.append((token, []))
            elif token in ("]", "}") and stack:
                opener, members = stack.pop()
                if members and opener == ("[" if token == "]" else "{"):
                    groups.append(StaffGroup(min(members), max(members), "bracket" if opener == "[" else "brace"))
                if stack:
                    stack[-1][1].extend(members)
            elif token not in ("(", ")", "|") and token in self.voices and stack:
                part = self.voices[token].part
                stack[-1][1].append(moved.get(part, part))
        return sorted(groups, key=lambda g: (g.first, -g.last))

    def directive(self, text: str) -> None:
        words = text.split()
        if words and words[0].lower() in ("score", "staves") and not self.score_layout:
            self.score_layout = text.split(None, 1)[1] if len(words) > 1 else ""
            return
        if len(words) >= 3 and words[0].upper() == "MIDI":
            target = self.current or (self.voice(self.order[-1]) if self.order else None)
            if target is None:
                target = self.voice("_default")
            part = self.score.parts[target.part]
            if words[1].lower() == "program" and words[-1].isdigit():
                part.program = max(0, min(127, int(words[-1])))
            elif words[1].lower() == "channel" and words[2].isdigit() and int(words[2]) == 10:
                part.drums = True

    def field(self, letter: str, value: str, header: bool) -> None:
        if letter == "T":
            if not self.score.title and value:
                self.score.title = value
            elif value:
                self.titles.append(value)
        elif letter == "C" and header:
            self.score.composer = self.score.composer or value
        elif letter == "M":
            self.meter = parse_meter(value)
            if header and self.unit is None and self.meter is not None and self.meter[0] / self.meter[1] < 0.75:
                self.unit = Fraction(1, 16)
            self.set_time()
        elif letter == "L":
            unit = parse_unit(value)
            if unit:
                self.unit = unit
        elif letter == "Q":
            if header:
                self.pending_tempo = value
            else:
                self.tempo(value)
        elif letter == "K":
            key = parse_key(value)
            if header:
                self.header_key = key
                for voice in self.voices.values():
                    voice.key = {**key_alterations(key[0]), **key[2]}
                self.builder.measure(0).key = (key[0], key[1])
                if self.pending_tempo:
                    self.tempo(self.pending_tempo, at_start=True)
                if self.unit is None:
                    self.unit = Fraction(1, 8)
            else:
                self.key_change(key)
        elif letter == "V":
            words = value.split(None, 1)
            if not words:
                return
            voice = self.voice(words[0], words[1] if len(words) > 1 else "")
            if not header:
                self.current = voice
        elif letter == "w" and not header:
            self.lyrics(value)

    def set_time(self) -> None:
        if self.meter is None:
            return
        voice = self.current
        index = voice.measure if voice else 0
        if voice and voice.position > voice.measure_start:
            index += 1
        self.builder.measure(index).time = self.meter

    def tempo(self, value: str, at_start: bool = False) -> None:
        bpm = parse_tempo(value, self.unit or Fraction(1, 8))
        if not bpm or not 5 <= bpm <= 1000:
            return
        voice = self.current
        if at_start or voice is None:
            measure, offset = self.builder.measure(0), Fraction(0)
        elif not self.primary:
            return
        else:
            measure, offset = self.builder.measure(voice.measure), voice.position - voice.measure_start
        measure.tempos = [t for t in measure.tempos if t[0] != offset] + [(offset, bpm)]

    def key_change(self, key: tuple[int, bool, dict[str, int]]) -> None:
        voice = self.ensure_voice()
        voice.key = {**key_alterations(key[0]), **key[2]}
        index = voice.measure + (1 if voice.position > voice.measure_start else 0)
        self.builder.measure(index).key = (key[0], key[1])

    def lyrics(self, text: str) -> None:
        """A w: line: the first after some music is verse 1 of the notes since the previous w: lines, the next ones
        under the same music verses 2, 3..."""
        voice = self.ensure_voice()
        if voice.lyric_verse == 0:
            voice.lyric_block, voice.lyric_queue = voice.lyric_queue, []
        voice.lyric_verse += 1
        for note, item in zip(voice.lyric_block, parse_verse(text)):
            set_syllable(note, voice.lyric_verse, item if isinstance(item, Syllable) else None)

    # music ----------------------------------------------------------------
