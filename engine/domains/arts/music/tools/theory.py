"""The MusicTheoryTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.music.tools.schemas import THEORY_INPUT_SCHEMA, THEORY_OPERATIONS

from engine.domains.arts.music.tools.common import _MusicTool, _json, _path, _voice_range, music_settings


# --------------------------------------------------------------------------- #
# Theory
# --------------------------------------------------------------------------- #

THEORY_ACTIONS = tuple(THEORY_OPERATIONS)


class MusicTheoryTool(_MusicTool):
    name = "music_theory"
    group = "general"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("melody_path",)
    description = ("Music theory computed by CarlEgid's code (use it instead of answering theory from memory): scale "
                   "notes, chord notes, intervals, the diatonic chords of a key, the likely key of a chord "
                   "progression, chord symbols transposed by semitones or to a key, Camelot codes, fretboard "
                   "positions (guitar, ukulele, bass, mandolin, banjo), instrument and voice ranges, the frequency of "
                   "a note, and fit_key: the transposition that fits a song's melody into the singer's range (the "
                   "profile saved with music_profile when voice_range is omitted). Key estimates are ranked "
                   "candidates, not certainties. To transpose a MIDI / score file use music_create transpose_file. "
                   "Returns JSON; changes nothing. Arguments of each action: find_tools 'music_theory <action>'.")
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    operation_key = "action"
    operations = THEORY_OPERATIONS
    input_schema = THEORY_INPUT_SCHEMA

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.theory import parse_note
        from engine.domains.arts.music import MusicError, harmony
        from engine.domains.arts.music.pitch import midi_to_hz

        action = str(arguments.get("action") or "")
        if action == "scale":
            result = harmony.scale_notes(str(arguments.get("tonic") or "C"), str(arguments.get("scale") or "major"))
        elif action == "chord":
            result = harmony.chord_notes(str(arguments.get("chord") or ""))
        elif action == "interval":
            result = harmony.interval(str(arguments.get("from_note") or ""), str(arguments.get("to_note") or ""))
        elif action == "diatonic":
            result = harmony.diatonic_chords(str(arguments.get("key") or "C major"), bool(arguments.get("sevenths")))
        elif action == "key_of_chords":
            result = harmony.key_of_chords([str(c) for c in arguments.get("chords") or []])
        elif action == "transpose_chords":
            semitones = arguments.get("semitones")
            result = harmony.transpose_chords([str(c) for c in arguments.get("chords") or []],
                                              int(semitones) if semitones is not None else None,
                                              str(arguments.get("from_key") or ""), str(arguments.get("to_key") or ""))
        elif action == "camelot":
            result = harmony.camelot(str(arguments.get("key") or ""))
        elif action == "fretboard":
            result = self._fretboard(arguments)
        elif action == "instrument_range":
            pitches = [parse_note(n) for n in arguments.get("notes") or []]
            result = harmony.range_check(str(arguments.get("instrument") or ""), pitches)
        elif action == "fit_key":
            result = self._fit(arguments, context)
        elif action == "frequency":
            a4 = float(music_settings(context).reference_a4)
            pitch = parse_note(str(arguments.get("note") or "A4"))
            result = {"note": str(arguments.get("note") or "A4"), "midi": pitch,
                      "frequency_hz": round(float(midi_to_hz(pitch, a4)), 3), "reference_a4": a4}
        else:
            raise MusicError(f"action must be one of {', '.join(THEORY_ACTIONS)}")
        return ToolResult(_json(result))

    @staticmethod
    def _fretboard(arguments: dict) -> dict:
        from engine.formats.midi.theory import parse_note
        from engine.domains.arts.music import harmony
        from engine.formats.musician_files.chords import parse_chord

        if arguments.get("chord"):
            chord = parse_chord(str(arguments["chord"]))
            if chord is None:
                raise ValueError(f"'{arguments['chord']}' is not a chord symbol")
            classes, flats = set(chord.pitch_classes), "b" in chord.root_text
        elif arguments.get("notes"):
            classes = {parse_note(f"{n}4") % 12 if not str(n)[-1:].isdigit() else parse_note(n) % 12
                       for n in arguments["notes"]}
            flats = any("b" in str(n)[1:] for n in arguments["notes"])
        else:
            scale = harmony.scale_notes(str(arguments.get("tonic") or "C"), str(arguments.get("scale") or "major"))
            classes = {parse_note(f"{n}4") % 12 for n in scale["notes"] if "?" not in n}
            flats = any("b" in n[1:] for n in scale["notes"])
        frets = max(1, min(24, int(arguments.get("frets") or 12)))
        return harmony.fretboard(classes, str(arguments.get("instrument") or "guitar"), frets, flats=flats)

    @staticmethod
    def _fit(arguments: dict, context: ToolContext) -> dict:
        from engine.domains.arts.music import MusicError, harmony
        from engine.domains.arts.music.melody import load, parse_range

        key = str(arguments.get("key") or "")
        if arguments.get("melody_path"):
            melody = load(_path(arguments, context, "melody_path"), part=arguments.get("part") or None)
            low, high = melody.low, melody.high
            key = key or melody.key
        elif arguments.get("melody_range"):
            low, high = parse_range(str(arguments["melody_range"]))
        else:
            raise MusicError("give melody_range (e.g. C4-D5) or melody_path (MIDI / score)")
        voice_low, voice_high, origin = _voice_range(arguments, context)
        result = harmony.fit_transposition(low, high, voice_low, voice_high, key)
        result["voice_range_from"] = origin
        return result
