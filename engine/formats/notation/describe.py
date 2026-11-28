"""
The readable description of a score (what inspect_file and summarize_document return) and its one-line summary
(the uploads' description).

describe(): title and composer, parts with their instruments, measures, time and key signatures with the measures
where they change, tempo marks, repeats and endings, the written length and the played length (repeats unrolled, in
seconds from the tempo map), notes and pitch range per part, the lyrics, and a bounded listing of the first measures
(measure: part: pitch duration, chords joined by "+"). The played length comes from the MIDI conversion.
Vocal and choral scores also get: each voice of a part (soprano and alto sharing a staff are two voices) with its
range, its tessitura and the notes outside the usual range of its role (engine/formats/notation/choir.py); the verses of the
lyrics per voice; the chord symbols; the brackets and braces of the layout (a choir on 2 or 4 staves, a piano).
"""

from __future__ import annotations

from fractions import Fraction

from engine.formats.notation.model import Score, beats_text, bpm_text, spell

MAX_LYRIC_CHARS = 400
MAX_LISTED_TUNES = 5
MAX_LYRIC_LINES = 12
MAX_LISTED_CHORDS = 32


def _pitch_name(pitch: int, fifths: int) -> str:
    step, alter, octave = spell(pitch, fifths)
    return f"{step}{'#' * alter if alter > 0 else 'b' * -alter}{octave}"


def key_label(key: tuple[int, bool] | None) -> str:
    from engine.formats.midi.theory import key_name

    return "none" if key is None else key_name(*key)


def _changes(score: Score, attribute) -> list[tuple[str, object]]:
    out, previous = [], object()
    for measure in score.measures:
        value = attribute(measure)
        if value != previous:
            out.append((measure.number, value))
            previous = value
    return out


def played_seconds(score: Score) -> tuple[float, int]:
    """(seconds played with repeats unrolled, measures played)."""
    from engine.formats.midi.analysis import Timing
    from engine.formats.notation.convert import to_midi
    from engine.formats.notation.model import play_order

    midi = to_midi(score)
    order = play_order(score.measures)
    end = sum((score.measures[i].length for i in order), Fraction(0))
    return Timing(midi).seconds(int(round(end * 480))), len(order)


def _bounded(text: str, limit: int = MAX_LYRIC_CHARS) -> str:
    return text[:limit] + ("..." if len(text) > limit else "")


def lyric_verses(score: Score) -> list[tuple[str, int, str]]:
    """(part / voice name, verse number, words) of every verse of every voice with lyrics."""
    from engine.formats.notation.choir import voice_names_of
    from engine.formats.notation.lyrics import lyric_voices, verse_words, verses_of_part

    out = []
    for part in score.parts:
        names = voice_names_of(part)
        for voice in lyric_voices(part):
            for number, pairs in enumerate(verses_of_part(part, voice), 1):
                words = verse_words(pairs)
                if words:
                    out.append((names.get(voice, part.name), number, words))
    return out


def lyrics_text(score: Score) -> str:
    """The first verse of the first voice with lyrics."""
    verses = lyric_verses(score)
    return _bounded(verses[0][2]) if verses else ""


def _lyrics_lines(score: Score) -> list[str]:
    verses = lyric_verses(score)
    if not verses:
        return []
    if len(verses) == 1:
        return [f"Lyrics: {_bounded(verses[0][2])}"]
    counts: dict[str, int] = {}
    for name, number, _ in verses:
        counts[name] = max(counts.get(name, 0), number)
    lines = ["Lyrics: " + "; ".join(f"{name} {count} verse{'s' if count > 1 else ''}" for name, count in counts.items())]
    shown: set[str] = set()
    for name, number, words in verses:
        # the same words in several voices (a homophonic choir) are listed once
        if words in shown:
            continue
        shown.add(words)
        if len(lines) > MAX_LYRIC_LINES:
            lines.append("  (more verses not listed)")
            break
        lines.append(f"  {name}, verse {number}: {_bounded(words, 240)}")
    return lines


def _voice_lines(score: Score, fifths: int) -> list[str]:
    """Each voice of the parts that have several voices or sing: range, tessitura, notes outside the usual range."""
    from engine.formats.notation.choir import USUAL_RANGES, is_vocal, voice_ranges

    from engine.formats.notation.lyrics import lyric_voices

    if not is_vocal(score):
        return []
    lines = []
    for part in score.parts:
        ranges = voice_ranges(part)
        # the sung parts: voices with a role (Soprano...) or with lyrics; an accompaniment is left out
        if not ranges or not (any(item.role for item in ranges) or lyric_voices(part)):
            continue
        for item in ranges:
            text = (f"  - {item.name}: range {_pitch_name(item.lowest, fifths)}-{_pitch_name(item.highest, fifths)}, "
                    f"tessitura {_pitch_name(item.tessitura[0], fifths)}-{_pitch_name(item.tessitura[1], fifths)}, "
                    f"{item.notes} notes")
            if item.role:
                low, high = USUAL_RANGES[item.role]
                usual = f"{_pitch_name(low, 0)}-{_pitch_name(high, 0)}"
                text += (f" ({item.outside} outside the usual {item.role} range {usual})" if item.outside
                         else f" (within the usual {item.role} range {usual})")
            lines.append(text)
    return lines


def _chord_lines(score: Score) -> list[str]:
    lines = []
    for part in score.parts:
        if part.chords:
            names = " ".join(c.text for c in part.chords[:MAX_LISTED_CHORDS])
            more = f" ... ({len(part.chords)} in all)" if len(part.chords) > MAX_LISTED_CHORDS else ""
            lines.append(f"Chord symbols over {part.name} ({len(part.chords)}): {names}{more}")
    return lines


def _layout_line(score: Score) -> str:
    pieces = []
    for group in score.groups:
        if not 0 <= group.first <= group.last < len(score.parts):
            continue
        names = [p.name for p in score.parts[group.first:group.last + 1]]
        staves = sum(max(1, p.staves) for p in score.parts[group.first:group.last + 1])
        label = f"{group.symbol} '{group.name}'" if group.name else group.symbol
        pieces.append(f"{label} over {', '.join(names)} ({staves} staves)")
    for part in score.parts:
        if part.staves >= 2:
            pieces.append(f"{part.name} on a grand staff")
    return ("Layout: " + "; ".join(pieces)) if pieces else ""


def describe_score(score: Score, max_measures: int = 16) -> str:
    from engine.formats.midi.theory import program_name

    lines = []
    head = f'"{score.title}"' if score.title else "(no title)"
    if score.composer:
        head += f" by {score.composer}"
    lines.append(head)
    lines.append(f"Parts ({len(score.parts)}):")
    fifths = (score.measures[0].key or (0, False))[0] if score.measures else 0
    for part in score.parts:
        sound = "drums (channel 10)" if part.drums else f"{program_name(part.program)} (program {part.program})"
        pitches = [p for n in part.notes for p in n.pitches]
        span = (f", range {_pitch_name(min(pitches), fifths)}-{_pitch_name(max(pitches), fifths)}"
                if pitches and not part.drums else "")
        voices = sorted({n.voice for n in part.notes})
        voice_text = f", {len(voices)} voices" if len(voices) > 1 else ""
        instrument = f" [{part.instrument}]" if part.instrument and part.instrument != part.name else ""
        clef = {"treble_8": ", treble clef sounding an octave lower", "alto": ", alto clef",
                "tenor": ", tenor clef"}.get(part.clef, "")
        lines.append(f"- {part.name}{instrument}: {sound}, {len(part.notes)} notes/chords{span}{voice_text}{clef}")
    voices = _voice_lines(score, fifths)
    if voices:
        lines.append("Voices (range, tessitura = where most of the notes lie):")
        lines += voices
    layout = _layout_line(score)
    if layout:
        lines.append(layout)
    times = _changes(score, lambda m: m.time)
    keys = _changes(score, lambda m: m.key)
    lines.append(f"Measures: {len(score.measures)}")
    lines.append("Time signature: " + "; ".join(f"{t[0]}/{t[1]}" + (f" from measure {n}" if i else "")
                                                for i, (n, t) in enumerate(times)))
    lines.append("Key: " + "; ".join(key_label(k) + (f" from measure {n}" if i else "") for i, (n, k) in enumerate(keys)))
    tempos = [(m.number, offset, bpm) for m in score.measures for offset, bpm in m.tempos]
    if tempos:
        shown = tempos[:12]
        lines.append("Tempo: " + "; ".join(f"{bpm_text(bpm)} bpm" + (f" at measure {n}" if i or n != "1" else "")
                                           + (f" beat {beats_text(o + 1)}" if o else "") for i, (n, o, bpm) in enumerate(shown))
                     + (f" (and {len(tempos) - 12} more)" if len(tempos) > 12 else ""))
    else:
        lines.append("Tempo: not marked (played at 120 bpm)")
    repeats = [m.number for m in score.measures if m.repeat_end]
    if repeats or any(m.endings for m in score.measures):
        endings = sorted({n for m in score.measures for n in m.endings})
        lines.append("Repeats: backward repeat at measure " + ", ".join(repeats[:20])
                     + (f"; volta endings {', '.join(map(str, endings))}" if endings else ""))
    try:
        seconds, played = played_seconds(score)
        minutes = f"{int(seconds // 60)}:{seconds % 60:04.1f}"
        lines.append(f"Length: {beats_text(score.end)} quarter notes written; played {minutes}"
                     + (f" ({played} measures with the repeats)" if played != len(score.measures) else ""))
    except Exception as exc:                      # the description must never fail on the timing
        lines.append(f"Length: {beats_text(score.end)} quarter notes ({type(exc).__name__})")
    lines += _lyrics_lines(score)
    lines += _chord_lines(score)
    lines.append(_listing(score, max_measures, fifths))
    if score.warnings:
        lines.append("Notes on reading: " + "; ".join(score.warnings[:8]))
    return "\n".join(lines)


def _listing(score: Score, max_measures: int, fifths: int) -> str:
    rows = []
    shown = score.measures[:max(1, max_measures)]
    for measure in shown:
        cells = []
        for part in score.parts:
            items = [n for n in part.notes if measure.start <= n.start < measure.start + measure.length]
            if not items:
                continue
            text = " ".join(("+".join(_pitch_name(p, fifths) for p in n.pitches)) + f":{beats_text(n.duration)}"
                            + ("~" if n.ties else "") for n in items[:24])
            cells.append(f"{part.name}: {text}" + (" ..." if len(items) > 24 else ""))
        rows.append(f"m{measure.number}: " + (" | ".join(cells) if cells else "(rest)"))
    more = len(score.measures) - len(shown)
    return (f"Notes (pitch:quarter notes, ~ = tied), first {len(shown)} measures:\n" + "\n".join(rows)
            + (f"\n(and {more} more measures)" if more > 0 else ""))


def describe_file(scores: list[Score], name: str, max_measures: int = 16) -> str:
    kind = scores[0].source_format if scores else "score"
    if len(scores) == 1:
        return f"Sheet music file {name} ({kind}): " + describe_score(scores[0], max_measures)
    parts = [f"Sheet music file {name} ({kind}): {len(scores)} tunes: "
             + "; ".join(f"{i + 1}. {s.title or '(no title)'}" for i, s in enumerate(scores[:40]))
             + (" ..." if len(scores) > 40 else "")]
    for number, score in enumerate(scores[:MAX_LISTED_TUNES], 1):
        parts.append(f"\n--- Tune {number} ---\n" + describe_score(score, min(max_measures, 8)))
    if len(scores) > MAX_LISTED_TUNES:
        parts.append(f"\n(tunes {MAX_LISTED_TUNES + 1}-{len(scores)} not detailed: create_score with source and tune "
                     "converts any of them)")
    return "\n".join(parts)


def short_description(scores: list[Score]) -> str:
    """One line: format, title, parts, measures, key, time, tempo, length."""
    score = scores[0]
    first = score.measures[0] if score.measures else None
    pieces = [f"{score.source_format} score"]
    if len(scores) > 1:
        pieces[0] += f" ({len(scores)} tunes, the first:"
    if score.title:
        pieces.append(f'"{score.title}"')
    pieces.append(f"{len(score.parts)} part{'s' if len(score.parts) != 1 else ''} ("
                  + ", ".join(p.name for p in score.parts[:6]) + (", ..." if len(score.parts) > 6 else "") + ")")
    pieces.append(f"{len(score.measures)} measures")
    if first:
        pieces.append(f"{first.time[0]}/{first.time[1]}")
        pieces.append(key_label(first.key))
        if first.tempos:
            pieces.append(f"{bpm_text(first.tempos[0][1])} bpm")
    try:
        seconds, _ = played_seconds(score)
        pieces.append(f"{seconds:.0f} s")
    except Exception:
        pass
    text = ", ".join(pieces)
    verses = lyric_verses(score)
    if verses:
        most = max(number for _, number, _ in verses)
        text += ", with lyrics" + (f" ({most} verses)" if most > 1 else "")
    if any(p.chords for p in score.parts):
        text += ", chord symbols"
    return text + (")" if len(scores) > 1 else "")
