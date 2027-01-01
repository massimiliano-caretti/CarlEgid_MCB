"""
The music tools' input schemas and operation catalogues (engine/domains/arts/music/tools/schemas.py and the tools):
calls real models make pass strict validation, calls the code cannot run are refused with the action's shape, and
the value lists repeated in the schemas match the engine's constants.
"""

from __future__ import annotations

import pytest

from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_help


def _tools():
    from engine.domains.arts.music.tools import AGENT_TOOLS

    return {tool.name: tool for tool in (cls() for cls in AGENT_TOOLS)}


def _check(name: str, arguments: dict):
    return tool_argument_check(_tools()[name], arguments, True)


def test_schema_value_lists_match_the_engine():
    from engine.domains.arts.music.exercises import PATTERNS
    from engine.domains.arts.music.practice import CODECS, DENOISE, PLATFORM_TARGETS
    from engine.domains.arts.music.tools import schemas
    from engine.formats.musician_files.chords import TUNINGS

    assert set(schemas.PLATFORMS) == set(PLATFORM_TARGETS)
    assert {f".{name}" for name in schemas.AUDIO_FORMATS} == set(CODECS)
    assert set(schemas.WARM_UP_PATTERNS) == set(PATTERNS)
    assert set(schemas.FRETTED_TUNINGS) == set(TUNINGS)
    denoise = schemas.AUDIO_INPUT_SCHEMA["properties"]["options"]["properties"]["denoise"]["enum"]
    assert set(denoise) == set(DENOISE)


@pytest.mark.parametrize("name, arguments", [
    ("music_audio", {"action": "practice", "path": "song.mp3", "tempo": 0.8}),
    ("music_audio", {"action": "practice", "path": "song.mp3", "semitones": "-2", "start": 10, "end": 20,
                     "repeat": 4}),
    ("music_audio", {"action": "master", "path": "mix.wav", "platform": "Apple Music"}),
    ("music_audio", {"action": "process", "path": "voice.wav", "options": {
        "highpass_hz": 80, "denoise": "medium", "eq": [{"freq_hz": 3000, "gain_db": 2}], "compress": True,
        "reverb": "hall", "limit_db": -1}, "lufs": -16}),
    ("music_audio", {"action": "process", "path": "voice.wav", "options": {"compress": {"ratio": 4}, "reverb": True}}),
    ("music_audio", {"action": "karaoke", "path": "song.flac"}),
    ("music_create", {"action": "warm_up", "patterns": ["five_note_scale"]}),
    ("music_create", {"action": "ear_training", "kind": "intervals", "count": 4, "seed": 9}),
    ("music_create", {"action": "check_answers", "key_file": "answers.json", "answers": ["M3", "P5"]}),
    ("music_create", {"action": "click_track", "bpm": "90", "bars": 2}),
    ("music_create", {"action": "lrc", "title": "Prova", "lines": [{"time_s": 1.5, "text": "Ciao"}]}),
    ("music_create", {"action": "transpose_file", "path": "song.mid", "to_key": "Eb major"}),
    ("music_create", {"action": "sight_singing", "key": "G major", "bars": 4, "voice_range": "A2-E4"}),
    ("music_theory", {"action": "scale", "tonic": "F", "scale": "major"}),
    ("music_theory", {"action": "fretboard", "chord": "Am", "instrument": "Guitar"}),
    ("music_theory", {"action": "transpose_chords", "chords": ["C", "Am"], "to_key": "D", "from_key": "C"}),
    ("music_theory", {"action": "fit_key", "melody_path": "song.musicxml", "part": 1}),
    ("music_lyrics", {"text": "nel mezzo del cammin di nostra vita"}),
    ("music_lyrics", {"action": "compare", "text": "a", "translation": "b", "language": "it"}),
    ("music_profile", {}),
    ("music_profile", {"action": "set", "voice_range": "A2-E4", "voice_type": "baritone"}),
    ("music_identify", {"folder": "Music", "threshold": 0.9}),
    ("music_identify", {"path": "song.mp3", "online": True}),
    ("music_intonation", {"path": "take.wav", "target": "song.mid", "part": 2}),
    ("music_intonation", {"path": "take.wav", "notes": "C4:1 D4:1 E4:2", "bpm": 90, "tolerance_cents": 30}),
    ("music_pitch", {"path": "take.wav", "max_notes": "40"}),
    ("music_voice", {"path": "take.wav"}),
    ("music_analyse", {"path": "song.mp3", "what": "loudness"}),
])
def test_calls_real_models_make_validate(name, arguments):
    check = _check(name, arguments)
    assert check.violations == [], check.violations


@pytest.mark.parametrize("name, arguments, missing", [
    ("music_audio", {"action": "process", "path": "voice.wav"}, "options"),
    ("music_create", {"action": "lrc", "title": "Prova"}, "lines"),
    ("music_create", {"action": "check_answers", "answers": ["M3"]}, "key_file"),
    ("music_create", {"action": "transpose_file", "semitones": 2}, "path"),
    ("music_theory", {"action": "chord"}, "chord"),
    ("music_theory", {"action": "interval", "from_note": "C4"}, "to_note"),
    ("music_lyrics", {"action": "compare", "text": "a"}, "translation"),
    ("music_profile", {"action": "set"}, "voice_range"),
])
def test_calls_the_code_cannot_run_are_refused_for_their_action(name, arguments, missing):
    check = _check(name, arguments)
    assert check.violations and any(missing in line for line in check.violations), check.violations
    assert check.operation == arguments["action"]


@pytest.mark.parametrize("name, arguments", [
    ("music_audio", {"action": "practice", "path": "a.wav", "tempo": 8}),           # the code allows 0.25-4
    ("music_audio", {"action": "master", "path": "a.wav", "lufs": -2}),             # the code allows -40..-5
    ("music_audio", {"action": "process", "path": "a.wav", "options": {"denoise": "extreme"}}),
    ("music_create", {"action": "warm_up", "patterns": ["yodel"]}),
    ("music_create", {"action": "click_track", "bpm": 900}),
    ("music_audio", {"action": "practice", "path": "a.wav", "semitones": 30}),      # the code allows -24..24
    ("music_audio", {"action": "process", "path": "a.wav", "options": {"highpass_hz": 5000}}),
    ("music_create", {"action": "ear_training", "intervals": [13]}),                 # "intervals are 1..12"
    ("music_create", {"action": "lrc", "lines": []}),                                 # nothing to write: it fails
    ("music_theory", {"action": "fretboard", "instrument": "chitarra"}),              # no tuning for it
    ("music_intonation", {"path": "t.wav", "notes": "C4:1", "tolerance_cents": -5}),  # every note out of tune
])
def test_values_the_code_rejects_are_refused(name, arguments):
    assert _check(name, arguments).violations


@pytest.mark.parametrize("name, arguments", [
    ("music_audio", {"action": "practice", "path": "a.wav", "tempo": 0, "repeat": 100, "start": 1, "end": 2}),
    ("music_create", {"action": "ear_training", "count": 50, "kind": "dictation"}),
    ("music_create", {"action": "ear_training", "count": 0}),
    ("music_create", {"action": "sight_singing", "bars": 0}),
    ("music_create", {"action": "sight_singing", "bars": 40}),
    ("music_create", {"action": "click_track", "bpm": 0, "tempo": 90, "bars": 1000, "beats_per_bar": 32,
                      "subdivision": 8}),
    ("music_theory", {"action": "fretboard", "chord": "C", "frets": 30}),
    ("music_theory", {"action": "fretboard", "chord": "C", "frets": 0}),
    ("music_pitch", {"path": "a.wav", "max_notes": 1000}),
    ("music_pitch", {"path": "a.wav", "max_notes": 0}),
    ("music_identify", {"folder": "Music", "threshold": 0}),
    ("music_intonation", {"path": "t.wav", "notes": "C4:1", "tolerance_cents": 0}),
])
def test_values_the_code_clamps_or_defaults_pass(name, arguments):
    check = _check(name, arguments)
    assert check.violations == [], check.violations


def test_operation_catalogues_are_consultable():
    tools = _tools()
    for name in ("music_audio", "music_create", "music_theory", "music_lyrics", "music_profile"):
        tool = tools[name]
        assert tool.operation_key == "action"
        listing = operation_help(tool)
        assert all(f"- {action}:" in listing for action in tool.input_schema["properties"]["action"]["enum"])
    assert '"freq_hz"' in operation_help(tools["music_audio"], "process")
    assert '"default":100' in operation_help(tools["music_create"], "click_track")


def test_annotations_state_the_verified_behaviour():
    tools = _tools()
    hints = {name: tool.definition().annotations for name, tool in tools.items()}
    for name in ("music_analyse", "music_pitch", "music_voice", "music_theory", "music_lyrics"):
        assert hints[name].read_only_hint is True and hints[name].open_world_hint is False, name
    for name in ("music_audio", "music_create", "music_intonation"):
        assert hints[name].read_only_hint is False and hints[name].destructive_hint is False, name
    assert hints["music_identify"].open_world_hint is True                       # AcoustID lookup, with consent
    assert hints["music_profile"].destructive_hint is True                       # set replaces the saved profile
