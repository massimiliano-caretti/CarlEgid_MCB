"""
Descriptions and input schemas of create_chord_sheet, convert_tablature and create_daw_project
(engine/tools/media/musician_files/). Kept apart so that musician_files.py holds only the behaviour.

The JSON tablature follows engine/formats/musician_files/tab.py from_json, the DAW description
engine/formats/musician_files/daw/build.py normalize: both report their own problems and accept extra keys, so the
nested objects never set additionalProperties false; the bounds below are the ones normalize / from_json refuse.
"""

from __future__ import annotations

from engine.tools.framework.operations import OperationSpec

CHORD_FORMATS = ("chordpro", "txt", "pdf", "png")
TAB_FORMATS = ("musicxml", "midi", "tab", "png")
CHORD_INSTRUMENTS = ("guitar", "ukulele", "baritone ukulele", "bass", "mandolin", "banjo")   # chords.TUNINGS

BEATS = "quarter-note beats"
TUNING = {"description": "standard, drop d... or notes"}
TIME_SIGNATURE = {"type": "string", "description": "e.g. 3/4", "default": "4/4"}
OUTPUT_NOTE = "New files in the outputs folder."

CHORD_SHEET_DESCRIPTION = (
    "Chord sheets in ChordPro (lyrics with [C]chords, {title:}, {key:}, {capo:}, {soc}...{eoc}): reads a file (source; "
    "sources = a songbook) or text (ChordPro or chords over lyrics); transposes (transpose = semitones, or key = the "
    "target key, which wins); capo moves the capo keeping the sound (0 = none); writes chordpro, txt, pdf (songbook "
    "with diagrams; LuaLaTeX when installed, else Pillow) and png (chord diagrams). " + OUTPUT_NOTE + " Tablatures: "
    "convert_tablature."
)

CHORD_SHEET_SCHEMA = {
    "type": "object",
    "properties": {
        "source": {"type": "string", "description": "A ChordPro or chord sheet file"},
        "sources": {"type": "array", "items": {"type": "string"},
                    "description": "Several songs for one songbook"},
        "text": {"type": "string", "description": "Chord sheet text instead"},
        "transpose": {"type": "integer", "description": "Semitones"},
        "key": {"type": "string", "description": "Target key, e.g. Em"},
        "capo": {"type": "integer", "description": "New capo fret 0-12"},
        "formats": {"type": "array", "items": {"type": "string", "enum": list(CHORD_FORMATS)},
                    "description": "Files to write", "default": ["chordpro", "pdf"]},
        "instrument": {"type": "string", "enum": list(CHORD_INSTRUMENTS),
                       "description": "Diagrams for (setting musicfiles.chord_instrument)"},
        "title": {"type": "string", "description": "Song or songbook title"},
        "filename": {"type": "string", "description": "File name without extension"},
    },
}

# The JSON tablature, declared tersely (the schema travels in every request offering the tool); from_json also
# reads composer, instrument, capo per track and a chord as frets [[string, fret], ...], and refuses a tab without
# tracks with the expected shape (so no `required` / minItems here); tracks past the 16th are left out
TAB_JSON = {
    "type": ["object", "string"],
    "description": "{title, tempo, time_signature, tracks: [{name, tuning, capo, notes: [{start, duration, string, "
                   "fret}]}]} or its text",
    "properties": {
        "tracks": {"type": "array", "description": "Up to 16", "items": {"type": "object", "properties": {
            "notes": {"type": "array", "description": "Notes", "items": {"type": "object", "properties": {
                "fret": {"type": "integer", "description": "0-24"}}}}}}},
    },
}

TABLATURE_DESCRIPTION = (
    "Tablature from Guitar Pro (read only), ASCII tab (source/text), a score / MIDI (frets from tuning, capo) or tab "
    "JSON (quarter notes, string 1 = highest) -> MusicXML + TAB, MIDI, ASCII tab, PNG piano roll. " + OUTPUT_NOTE
)

TABLATURE_SCHEMA = {
    "type": "object",
    "properties": {
        "source": {"type": "string", "description": "Source file"},
        "text": {"type": "string", "description": "ASCII tab"},
        "tab": TAB_JSON,
        "formats": {"type": "array", "items": {"type": "string", "enum": list(TAB_FORMATS)},
                    "description": "Outputs", "default": ["musicxml", "midi", "tab"]},
        "tracks": {"type": "array", "items": {"type": "integer", "minimum": 1}, "description": "From 1"},
        "tuning": {"description": "Score/MIDI: " + TUNING["description"]},  # a name or a list of notes
        "capo": {"type": "integer", "description": "Score/MIDI 0-12", "default": 0},
        "time_signature": {**TIME_SIGNATURE, "description": "ASCII tab"},
        "tempo": {"type": "number", "description": "ASCII tab BPM", "default": 120},
        "filename": {"type": "string", "description": "Output name"},
    },
}

DAW_DESCRIPTION = (
    "Writes a DAW project from JSON and reads it back to check it: format reaper (.rpp), lmms (.mmp, no markers) or "
    "hydrogen (.h2song). project = {title, tempo, time_signature, markers, tracks: [{name, volume, pan, clips, "
    "notes}]}; hydrogen: {instruments, patterns, sequence}. Times in quarter-note beats; audio files are referenced. "
    "Full shape: find_tools 'create_daw_project <format>'. " + OUTPUT_NOTE + " Ardour / Audacity / Ableton: "
    "inspect_file."
)

# The DAW description in full: the catalogue of the `format` argument (find_tools 'create_daw_project <format>';
# validation merges it back). normalize also reads sample_rate, markers[].time, tracks[].volume_db / mute,
# clips[].name, instruments[].drum / volume / mute, and checks every bound itself
_NOTE = {"type": "object", "description": "{pitch, start, duration, velocity}", "properties": {
    "pitch": {"description": "C4 or a MIDI number"}}}
_CLIP = {"type": "object", "required": ["file"], "description": "{file, start, length}", "properties": {
    "file": {"type": "string", "description": "Audio file (referenced)"}}}
_HIT = {"type": "object", "description": "{instrument, beat, velocity}", "properties": {
    "instrument": {"description": "Name or index from 0"}}}
_TITLE_TEMPO = {"title": {"type": "string", "description": "Title"},
                "tempo": {"type": "number", "description": "BPM", "default": 120}}
_PROJECT = {"type": ["object", "string"], "description": "Project (or JSON text)"}
_COMMON = {
    **_TITLE_TEMPO,
    "time_signature": TIME_SIGNATURE,
    "markers": {"type": "array", "description": "{name, beat, end_beat (a Reaper region)}; Hydrogen: timeline tags",
                "items": {"type": "object", "properties": {"name": {"type": "string", "description": "Marker name"}}}},
}
_TRACKS_PROJECT = {**_PROJECT, "properties": {
    **_COMMON,
    "tracks": {"type": "array", "description": "{name, volume (1 = 0 dB), pan (-1..1), mute, clips, notes}", "items": {
        "type": "object", "properties": {
            "clips": {"type": "array", "items": _CLIP, "description": "Audio clips"},
            "notes": {"type": "array", "items": _NOTE, "description": "MIDI notes"}}}},
}}
_KIT_PROJECT = {**_PROJECT, "properties": {
    **_COMMON,
    "instruments": {"type": "array", "description": "The kit: {name, sample}", "items": {
        "type": "object", "required": ["sample"],
        "properties": {"sample": {"type": "string", "description": "Sample file"}}}},
    "patterns": {"type": "array", "description": "{name, length, hits}", "items": {
        "type": "object", "properties": {"hits": {"type": "array", "items": _HIT, "description": "Drum hits"}}}},
    "sequence": {"type": "array", "items": {"type": "string"}, "description": "Pattern names in order"},
}}


def _daw(summary: str, project: dict) -> OperationSpec:
    return OperationSpec(summary, {"type": "object", "properties": {"project": project}, "required": ["project"]})


DAW_OPERATIONS = {
    "reaper": _daw("Reaper .rpp: tracks with audio clips and MIDI notes, markers", _TRACKS_PROJECT),
    "lmms": _daw("LMMS .mmp: tracks with audio clips and MIDI notes (markers are left out)", _TRACKS_PROJECT),
    "hydrogen": _daw("Hydrogen .h2song: instruments with samples, patterns of hits, a sequence of pattern names; "
                     "markers become timeline tags",
                     _KIT_PROJECT),
}

DAW_SCHEMA = {
    "type": "object",
    "properties": {
        "format": {"type": "string", "enum": list(DAW_OPERATIONS), "description": "Project format"},
        "project": {**_PROJECT, "properties": _TITLE_TEMPO},
        "filename": {"type": "string", "description": "Output name"},
    },
    "required": ["format", "project"],
}
