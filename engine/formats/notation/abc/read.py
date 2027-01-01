"""Reading ABC tunes into Scores (_TuneReader: header fields, music lines, bars, lyrics)."""

from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from engine.formats.notation.model import (
    NotationError, Part, Score, ScoreBuilder, key_alterations,
)
from engine.formats.common.budget import check_size

from engine.formats.notation.abc.read_header import _HeaderFields
from engine.formats.notation.abc.read_music import _MusicLine
from engine.formats.notation.abc.common import (
    CLEF_NAMES,
    FIELD_LINE,
    MAX_FILE_BYTES,
    MAX_TUNES,
    _Voice,
)


class _TuneReader(_HeaderFields, _MusicLine):
    def __init__(self, lines: list[str], max_notes: int):
        self.lines = lines
        self.builder = ScoreBuilder("ABC", max_notes)
        self.score = self.builder.score
        self.unit: Fraction | None = None
        self.meter: tuple[int, int] | None = (4, 4)
        self.voices: dict[str, _Voice] = {}
        self.order: list[str] = []
        self.current: _Voice | None = None
        self.header_key: tuple[int, bool, dict[str, int]] = (0, False, {})
        self.pending_tempo: str | None = None
        self.warned: set[str] = set()
        self.titles: list[str] = []
        self.score_layout = ""                                         # the %%score / %%staves directive

    # voices and parts -----------------------------------------------------
    def voice(self, vid: str, definition: str = "") -> _Voice:
        if vid not in self.voices:
            name = ""
            found = re.search(r'(?:name|nm)\s*=\s*"([^"]*)"', definition) or re.search(r"(?:name|nm)\s*=\s*(\S+)", definition)
            if found:
                name = found.group(1)
            # "P1v2": the second voice of the part written as V:P1 (how write_abc writes polyphony)
            extra = re.fullmatch(r"(.+)v(\d)", vid)
            if extra and extra.group(1) in self.voices:
                voice = _Voice(vid, self.voices[extra.group(1)].part, voice_number=int(extra.group(2)),
                               base_voice=int(extra.group(2)))
                part = self.score.parts[voice.part]
                own = name.strip()
                if own and own != f"{part.name} {extra.group(2)}":
                    # the voices of a shared staff keep their names ("Soprano/Alto" + "Alto")
                    part.voice_names[int(extra.group(2))] = own
                    names = part.name.split("/")
                    if 1 not in part.voice_names and len(names) > 1:
                        part.voice_names[1] = names[0].strip()
            else:
                part = Part(name or (vid if vid != "_default" else (self.score.title or "Melody")))
                clef = re.search(r"(?:^|\s)clef\s*=\s*(\S+)", definition)
                if clef:
                    part.clef = CLEF_NAMES.get(clef.group(1).lower(), "")
                voice = _Voice(vid, self.builder.add_part(part))
            fifths, _, explicit = self.header_key
            voice.key = {**key_alterations(fifths), **explicit}
            self.voices[vid] = voice
            self.order.append(vid)
        elif definition and self.voices[vid].base_voice == 1:
            found = re.search(r'(?:name|nm)\s*=\s*"([^"]*)"', definition)
            if found:
                self.score.parts[self.voices[vid].part].name = found.group(1)
        return self.voices[vid]

    @property
    def primary(self) -> bool:
        return self.current is not None and self.order and self.current.vid == self.order[0]

    def warn(self, text: str) -> None:
        if text not in self.warned:
            self.warned.add(text)
            self.score.warnings.append(text)

    # reading --------------------------------------------------------------
    def read(self) -> Score:
        in_header = True
        for raw in self.lines:
            line = raw.rstrip("\n").rstrip("\r")
            if line.startswith("%%"):
                self.directive(line[2:])
                continue
            if line.lstrip().startswith("%") or not line.strip():
                continue
            match = FIELD_LINE.match(line)
            if match and (in_header or match.group(1) in "KLMQVwWTPNRIrsm+"):
                letter, value = match.group(1), match.group(2).split("%")[0].strip() if match.group(1) != "w" else match.group(2)
                if in_header and letter == "K":
                    self.field("K", value, header=True)
                    in_header = False
                    continue
                self.field(letter, value, header=in_header)
                continue
            if in_header:
                in_header = False             # music without a K: line: read anyway
            self.music(line)
        if not self.voices:
            self.voice("_default")
        if not self.score.title and self.titles:
            self.score.title = self.titles[0]
        score = self.builder.finish()
        moved = self.merge_shared_staves(score)
        score.groups = self.layout_groups(moved)
        return score

    def ensure_voice(self) -> _Voice:
        if self.current is None:
            self.current = self.voice(self.order[0]) if self.order else self.voice("_default")
        if self.unit is None:
            self.unit = Fraction(1, 8)
        return self.current



def split_tunes(text: str) -> list[list[str]]:
    """The lines of every tune (a file without X: lines is one tune)."""
    lines = text.splitlines()
    tunes: list[list[str]] = []
    current: list[str] | None = None
    keyed = False                           # the current tune has its K: line (kept, not searched at every line)
    for line in lines:
        if line.startswith("X:"):
            current = [line]
            keyed = False
            tunes.append(current)
            if len(tunes) > MAX_TUNES:
                raise NotationError(f"too many tunes in the file (limit {MAX_TUNES})")
        elif current is not None:
            if not line.strip() and len(current) > 1 and keyed:
                current = None              # a blank line ends the tune
            else:
                current.append(line)
                keyed = keyed or (line.startswith("K:") and FIELD_LINE.match(line) is not None)
    if not tunes and any(line.startswith("K:") for line in lines):
        tunes = [lines]                     # a single tune without its X: line
    return tunes


def parse_abc(text: str, max_notes: int = 200_000) -> list[Score]:
    """
    Every tune of the text. max_notes bounds the notes of all the tunes together: a large collection is read up to
    the limit (the last tune read says so), a single tune over it is refused.
    """
    scores: list[Score] = []
    left = max_notes
    tunes = split_tunes(text)
    skipped: list[str] = []
    for number, lines in enumerate(tunes):
        try:
            try:
                score = _TuneReader(lines, left).read() if left > 0 else None
            except NotationError:
                raise
            except (ValueError, OverflowError, ZeroDivisionError) as exc:    # int() of a 5000-digit length...
                raise NotationError(f"a number of the tune cannot be read ({exc})") from exc   # (review 2026-10-29)
        except NotationError as exc:
            if not scores and (len(tunes) == 1 or str(exc).startswith("too many notes")):
                raise
            if not str(exc).startswith("too many notes"):
                # a damaged tune is skipped, the later ones still read (they were all dropped under a false
                # "note limit": review 2026-10-29)
                skipped.append(f"tune {number + 1} skipped: {exc}")
                continue
            score = None
        if score is None:
            scores[-1].warnings.append(f"only the first {number} of {len(tunes)} tunes were read (note limit "
                                       f"{max_notes:,} for the whole file)")
            break
        left -= score.note_count
        if score.note_count or score.title:
            scores.append(score)
    if not scores:
        raise NotationError("; ".join(skipped) if skipped else
                            "no ABC tune found (a tune starts with X:, has a K: line and notes)")
    scores[0].warnings += skipped
    return scores


def read_abc(path: Path, max_notes: int = 200_000) -> list[Score]:
    path = Path(path)
    check_size(path, MAX_FILE_BYTES, NotationError, "file too large ({size:,} bytes, limit {limit:,})")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return parse_abc(text, max_notes)
