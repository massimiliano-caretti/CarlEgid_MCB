"""
engine/formats/midi: the Standard MIDI File reader / writer, the analysis, the JSON score, the piano roll and the synthesizer.

  - writer -> reader round trip: tempo (and a tempo change), time signature, key signature, names, notes with their
    timing, the drums on channel 10, running status (the writer uses it, the reader reads a hand-made track that
    relies on it, and a file written without it is longer but identical once read);
  - malformed or hostile files are refused with a MidiError (a ValueError) and never crash: random bytes, a
    truncated header, an over-long variable-length number, a data byte without status, a forbidden status byte, too
    many events, a file over the size limit, a bad SMPTE division; a truncated track is read up to where it ends;
    sysex is skipped safely; a RIFF RMID wrapper and format 2 are read;
  - the description: format, tracks, instruments (GM names, drums), tempo map, time signature, key, duration,
    note count, range, the bar:beat note listing (bounded), lyrics of a .kar;
  - the score: note names, chords, sequences, patterns with repeat, readable errors (pitch range, unknown
    instrument, overlapping same-pitch notes, too long, too many notes);
  - the piano roll is a non-empty PNG; the WAV lasts the score's duration (plus the release tail) and is normalised;
    fluidsynth is used only when both the program and a SoundFont exist.
"""

from __future__ import annotations

import struct
import wave

import numpy as np
import pytest

from engine.formats.midi import analysis, render, smf
from engine.formats.midi import score as sc
from engine.formats.midi.theory import note_name, parse_chord, parse_key, parse_note, resolve_instrument

SONG = {
    "title": "Little song", "tempo": [{"beat": 0, "bpm": 100}, {"bar": 3, "bpm": 80}], "time_signature": "3/4",
    "key": "D minor",
    "patterns": {"beat": [{"pitch": "kick", "start": 0}, {"pitch": "snare", "start": 1}, {"pitch": "snare", "start": 2},
                          {"pitch": "hihat", "start": 0, "duration": 0.5}, {"pitch": "hihat", "start": 1.5, "duration": 0.5}]},
    "tracks": [
        {"name": "Melody", "instrument": "violin", "sequence": "D5:1 F5:1 A5:1 G5:2 F5:1 E5:1.5 D5:0.5 C#5:1 D5:3"},
        {"name": "Harmony", "instrument": "piano", "velocity": 70,
         "notes": [{"chord": "Dm", "octave": 3, "start": 0, "duration": 3}, {"chord": "Gm", "octave": 3, "start": 3, "duration": 3},
                   {"chord": "A7", "octave": 3, "start": 6, "duration": 3}, {"pitch": ["D3", "F3", "A3"], "start": 9, "duration": 3}]},
        {"name": "Drums", "instrument": "drums", "notes": [{"pattern": "beat", "start": 0, "repeat": 4}]},
    ],
}


def song_midi() -> smf.MidiFile:
    return sc.score_to_midi(sc.parse_score(SONG))


# --------------------------------------------------------------------------- #
# Round trip
# --------------------------------------------------------------------------- #

def test_round_trip_keeps_tempo_signature_notes_and_drums():
    midi = song_midi()
    data = smf.write_midi_bytes(midi)
    back = smf.read_midi_bytes(data)
    assert back.format == 1 and back.division == 480 and len(back.tracks) == 4 and not back.warnings
    assert [t.name for t in back.tracks] == ["Little song", "Melody", "Harmony", "Drums"]
    timing = analysis.Timing(back)
    assert [(tick, round(timing.bpm(t))) for tick, t in timing.tempos] == [(0, 100), (6 * 480, 80)]
    assert timing.signatures == [(0, (3, 4))]
    assert timing.keys == [(0, (-1, True))]
    notes = analysis.extract_notes(back)
    melody = [n for n in notes if n.track == 1]
    assert [note_name(n.pitch) for n in melody] == ["D5", "F5", "A5", "G5", "F5", "E5", "D5", "C#5", "D5"]
    assert [(n.start, n.end) for n in melody[:4]] == [(0, 480), (480, 960), (960, 1440), (1440, 2400)]
    assert all(n.program == 40 and n.channel == 0 for n in melody)               # violin on channel 1
    drums = [n for n in notes if n.drums]
    assert len(drums) == 20 and {n.channel for n in drums} == {9}                # channel 10
    assert {n.pitch for n in drums} == {36, 38, 42}
    harmony = [n for n in notes if n.track == 2]
    assert len(harmony) == 3 + 3 + 4 + 3 and all(n.velocity == 70 for n in harmony)
    # The bytes written again from what was read are the same
    assert smf.write_midi_bytes(back) == data
    # tempo map in seconds: 6 beats at 100 bpm, then 80 bpm
    assert timing.seconds(6 * 480) == pytest.approx(3.6)
    assert timing.seconds(9 * 480) == pytest.approx(3.6 + 3 * 0.75)
    assert timing.position(7 * 480 + 240) == "3:2.5"


def test_running_status_written_and_read():
    midi = song_midi()
    compact = smf.write_midi_bytes(midi, running_status=True)
    full = smf.write_midi_bytes(midi, running_status=False)
    assert len(compact) < len(full)
    a, b = smf.read_midi_bytes(compact), smf.read_midi_bytes(full)
    assert analysis.extract_notes(a) == analysis.extract_notes(b)
    # A hand-made track: one 0x90 status then data pairs only (note-on with velocity 0 = note-off)
    events = bytes([0x00, 0x90, 60, 100, 0x60, 60, 0, 0x00, 64, 90, 0x60, 64, 0, 0x00, 0xFF, 0x2F, 0x00])
    data = b"MThd" + struct.pack(">IHHH", 6, 0, 1, 96) + b"MTrk" + struct.pack(">I", len(events)) + events
    notes = analysis.extract_notes(smf.read_midi_bytes(data))
    assert [(n.pitch, n.start, n.end, n.velocity) for n in notes] == [(60, 0, 96, 100), (64, 96, 192, 90)]


def test_sysex_riff_and_format_2_are_read():
    sysex = bytes([0x00, 0xF0, 0x05, 0x7E, 0x7F, 0x09, 0x01, 0xF7])
    events = sysex + bytes([0x00, 0xC0, 5, 0x00, 0x90, 67, 80, 0x30, 0x80, 67, 0]) + bytes([0x00, 0xFF, 0x2F, 0x00])
    smf_bytes = b"MThd" + struct.pack(">IHHH", 6, 2, 1, 48) + b"MTrk" + struct.pack(">I", len(events)) + events
    riff = b"RIFF" + struct.pack("<I", 4 + 8 + len(smf_bytes)) + b"RMID" + b"data" + struct.pack("<I", len(smf_bytes)) + smf_bytes
    midi = smf.read_midi_bytes(riff)
    assert midi.format == 2 and midi.tracks[0].events[0].type == "sysex"
    notes = analysis.extract_notes(midi)
    assert [(n.pitch, n.program, n.end) for n in notes] == [(67, 5, 48)]
    assert "Electric Piano 2" in analysis.describe(midi)


# --------------------------------------------------------------------------- #
# Malformed and hostile files
# --------------------------------------------------------------------------- #

def header(fmt=0, tracks=1, division=96) -> bytes:
    return b"MThd" + struct.pack(">IHHH", 6, fmt, tracks, division)


def track(body: bytes) -> bytes:
    return b"MTrk" + struct.pack(">I", len(body)) + body


@pytest.mark.parametrize("data, reason", [
    (b"", "no MThd"),
    (b"hello world, not music at all" * 3, "no MThd"),
    (b"MThd\x00\x00", "truncated"),
    (b"MThd" + struct.pack(">IHHH", 6, 7, 1, 96), "unknown MIDI format"),
    (header(division=0) + track(b"\x00\xFF\x2F\x00"), "division of 0"),
    (header(division=0xE528) + track(b"\x00\xFF\x2F\x00"), "SMPTE"),             # 27 fps does not exist
    (header(tracks=5000), "too many tracks"),
    (header() + track(b"\xFF\xFF\xFF\xFF\x7F\x90\x3C\x40"), "longer than 4 bytes"),
    (header() + track(b"\x00\x3C\x40"), "without a status"),
    (header() + track(b"\x00\xF3\x01"), "not allowed"),
    (header() + track(b"\x00\x90\x3C\xC0"), "high bit"),
    (header(), "without tracks"),
])
def test_malformed_files_are_refused(data, reason):
    with pytest.raises(smf.MidiError) as caught:
        smf.read_midi_bytes(data)
    assert reason in str(caught.value)
    assert isinstance(caught.value, ValueError)


def test_limits_on_size_and_events(tmp_path):
    many = b"".join(bytes([0x00, 0x90, 60, 64, 0x00, 0x80, 60, 0]) for _ in range(600))
    data = header() + track(many)
    with pytest.raises(smf.MidiError, match="too many events"):
        smf.read_midi_bytes(data, max_events=1000)
    assert len(analysis.extract_notes(smf.read_midi_bytes(data))) == 600
    with pytest.raises(smf.MidiError, match="too large"):
        smf.read_midi_bytes(data, max_bytes=100)
    big = tmp_path / "big.mid"
    big.write_bytes(data)
    with pytest.raises(smf.MidiError, match="too large"):
        smf.read_midi(big, max_bytes=100)


def test_truncated_track_and_bad_lengths_are_read_safely():
    body = bytes([0x00, 0x90, 60, 100, 0x60, 0x80, 60, 0, 0x00, 0x90, 62])     # the last event is cut
    data = header() + b"MTrk" + struct.pack(">I", 5000) + body                 # a length beyond the file
    midi = smf.read_midi_bytes(data)
    assert [n.pitch for n in analysis.extract_notes(midi)] == [60]
    assert any("truncated" in w for w in midi.warnings) and any("end-of-track" in w for w in midi.warnings)
    # A meta event that claims more bytes than the track has
    data = header() + track(bytes([0x00, 0xFF, 0x03, 0x7F]) + b"abc")
    assert smf.read_midi_bytes(data).tracks[0].events == []
    # Random junk after a valid header never raises anything but MidiError
    rng = np.random.default_rng(1)
    for _ in range(300):
        junk = header() + track(bytes(rng.integers(0, 256, int(rng.integers(1, 64))).tolist()))
        try:
            midi = smf.read_midi_bytes(junk)
            analysis.describe(midi)
        except smf.MidiError:
            pass


# --------------------------------------------------------------------------- #
# Description
# --------------------------------------------------------------------------- #

def test_description_content():
    midi = smf.read_midi_bytes(smf.write_midi_bytes(song_midi()))
    text = analysis.describe(midi, max_notes=300, name="song.mid")
    for expected in ("format 1 (multi-track), 4 tracks", "Tempo map (2 changes): 100.0 bpm at 1:1", "80.0 bpm at 3:1",
                     "Time signature: 3/4 at bar 1", "Key signature: D minor", "Key estimated from the notes:",
                     "Instruments: Violin, Acoustic Grand Piano, Drums (channel 10)", "Violin (Strings)",
                     "channel 10 - drums - 20 notes", "pitch range D3 - A5", "Note listing",
                     "[Melody]", "1:1  D5  1  v90", "D3+F3+A3", "Bass Drum+Closed Hi-hat", "Duration:"):
        assert expected in text, expected
    # the listing is bounded
    short = analysis.describe(midi, max_notes=3)
    assert "listing limit reached" in short and short.count("  v") <= 3
    line = analysis.short_description(midi)
    assert line.startswith("MIDI file (format 1): 4 tracks") and "100 bpm" in line and "Violin" in line


def test_karaoke_lyrics_and_markers():
    events = (bytes([0x00, 0xFF, 0x01, 0x05]) + b"@KTit" + bytes([0x00, 0xFF, 0x06, 0x05]) + b"Verse"
              + bytes([0x00, 0xFF, 0x01, 0x03]) + b"/Hi" + bytes([0x00, 0x90, 60, 90, 0x60, 0x80, 60, 0])
              + bytes([0x00, 0xFF, 0x01, 0x06]) + b" there" + bytes([0x00, 0xFF, 0x2F, 0x00]))
    text = analysis.describe(smf.read_midi_bytes(header() + track(events)))
    assert "Lyrics / text" in text and "Hi there" in text and "@KTit" not in text
    assert "Markers: 1:1 Verse" in text


# --------------------------------------------------------------------------- #
# Score
# --------------------------------------------------------------------------- #

def test_theory_helpers():
    assert parse_note("C4") == 60 and parse_note("F#3") == 54 and parse_note("Bb2") == 46 and parse_note(69) == 69
    assert parse_chord("Am7", 3) == [57, 60, 64, 67] and parse_chord("C/E", 4) == [52, 60, 64, 67]
    assert parse_key("F#m") == (3, True) and parse_key("Bb major") == (-2, False) and parse_key("C") == (0, False)
    assert resolve_instrument("drums") == (0, True) and resolve_instrument("cello") == (42, False)
    assert resolve_instrument("Overdriven Guitar") == (29, False) and resolve_instrument(81) == (81, False)
    for bad in ("H4", "C10", 128, "do re mi"):
        with pytest.raises(ValueError):
            parse_note(bad)


def test_score_errors_are_readable():
    bad = {"tempo": 900, "time_signature": "5/3", "key": "Q major", "tracks": [
        {"name": "Lead", "instrument": "kazoo-tron", "notes": [{"pitch": "H4", "start": 0, "duration": 1},
                                                                 {"pitch": "C4", "start": -1, "duration": 1},
                                                                 {"pitch": "D4", "start": 0, "duration": 0}]},
        {"name": "Pad", "instrument": "pad", "notes": [{"pitch": "C4", "start": 0, "duration": 2},
                                                        {"pitch": "C4", "start": 1, "duration": 2}]},
    ]}
    with pytest.raises(sc.ScoreError) as caught:
        sc.parse_score(bad)
    text = str(caught.value)
    for expected in ("tempo 900 bpm is out of range", "time_signature 5/3 is not valid", "'Q major' is not a key",
                     "unknown instrument 'kazoo-tron'", "'H4' is not a note name", "start -1 is out of range",
                     "duration 0 must be greater than 0", "two C4 notes overlap"):
        assert expected in text, expected
    with pytest.raises(sc.ScoreError, match="more than the limit"):
        sc.parse_score({"tempo": 60, "tracks": [{"notes": [{"pitch": 60, "start": 0, "duration": 700}]}]}, max_seconds=600)
    with pytest.raises(sc.ScoreError, match="too many notes"):
        sc.parse_score({"tracks": [{"sequence": "C4:0.25 " * 50, "repeat": 50}]}, max_notes=1000)
    with pytest.raises(sc.ScoreError, match="non-empty list"):
        sc.parse_score({"tracks": []})
    with pytest.raises(sc.ScoreError, match="unknown pattern 'verse'"):
        sc.parse_score({"tracks": [{"notes": [{"pattern": "verse"}]}]})


def test_patterns_sequences_and_channels():
    score = sc.parse_score({"time_signature": "4/4", "patterns": {"riff": "E2:0.5 G2:0.5 A2:1"}, "tracks": [
        {"name": "Bass", "instrument": "bass", "notes": [{"pattern": "riff", "start": 4, "repeat": 3, "transpose": 2}]},
        {"name": "Kit", "channel": 10, "sequence": "kick:1 snare:1 kick+open_hihat:1 snare:1", "repeat": 2},
        {"name": "Keys", "instrument": 4, "sequence": "r:2 C4+E4+G4:2"},
    ]})
    bass, kit, keys = score.tracks
    assert [(n.pitch, n.start) for n in bass.notes[:4]] == [(42, 4), (45, 4.5), (47, 5), (42, 8)]   # one bar per copy
    assert len(bass.notes) == 9 and bass.channel == 0 and bass.program == 33
    assert kit.drums and kit.channel == 9 and len(kit.notes) == 10 and kit.notes[-1].start == 7
    assert {n.pitch for n in kit.notes} == {36, 38, 46}
    assert keys.channel == 1 and keys.program == 4 and [n.start for n in keys.notes] == [2, 2, 2]
    assert score.end_beat == 14 and score.seconds_at(14) == pytest.approx(7.0)      # last riff copy: beats 12-14


# --------------------------------------------------------------------------- #
# Piano roll and audio
# --------------------------------------------------------------------------- #

def test_piano_roll_png(tmp_path):
    from PIL import Image

    path = render.piano_roll(song_midi(), tmp_path / "roll.png", 800, 320)
    image = Image.open(path)
    assert image.size == (800, 320) and path.stat().st_size > 1000
    pixels = np.asarray(image.convert("RGB")).reshape(-1, 3)
    assert len({tuple(p) for p in pixels[::7]}) > 5                                # notes drawn, not a blank picture


def test_wav_length_matches_the_score(tmp_path):
    score = sc.parse_score(SONG)
    seconds = score.seconds_at(score.end_beat)
    path, truncated = render.render_wav(sc.score_to_midi(score), tmp_path / "song.wav", sample_rate=16000)
    with wave.open(str(path)) as handle:
        assert handle.getframerate() == 16000 and handle.getnchannels() == 1 and handle.getsampwidth() == 2
        length = handle.getnframes() / handle.getframerate()
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
    assert not truncated
    assert seconds <= length <= seconds + 1.3                                        # the score + the release tail
    assert 0.8 * 32767 < np.abs(samples).max() <= 0.9 * 32767                        # normalised to -1 dBFS
    # bounded by max_seconds
    _, cut = render.render_wav(sc.score_to_midi(score), tmp_path / "short.wav", sample_rate=8000, max_seconds=2)
    with wave.open(str(tmp_path / "short.wav")) as handle:
        assert cut and handle.getnframes() / handle.getframerate() == pytest.approx(2, abs=0.01)


def test_every_timbre_and_drum_renders():
    midi = sc.score_to_midi(sc.parse_score({"tracks": [
        {"instrument": program, "notes": [{"pitch": 60, "start": 0, "duration": 0.5}]} for program in (0, 9, 16, 24, 33, 48, 56, 81, 89)
    ] + [{"instrument": "drums", "sequence": "kick snare clap hihat open_hihat crash tom_low rim cowbell"}]}))
    samples, _ = render.synthesize(midi, 8000)
    assert np.isfinite(samples).all() and np.abs(samples).max() > 0.5
    assert {render.timbre_of(p, 0) for p in (0, 9, 16, 24, 33, 48, 56, 81, 89)} == {"piano", "plucked", "pad", "bass", "lead"}


def test_fluidsynth_only_with_program_and_soundfont(tmp_path, monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.tools.media.midi import render_listening_wav

    midi = song_midi()
    midi_path = smf.write_midi(midi, tmp_path / "s.mid")
    settings = MidiSettings(sample_rate=8000)
    _, note = render_listening_wav(midi, midi_path, tmp_path / "a.wav", settings)
    assert "simple built-in synthesizer" in note and "SoundFont" in note
    # A SoundFont configured but missing: the built-in synth, and the user is told
    settings.soundfont = str(tmp_path / "missing.sf2")
    _, note = render_listening_wav(midi, midi_path, tmp_path / "b.wav", settings)
    assert "was not found" in note
    # Both present: fluidsynth runs (here a fake that writes the WAV) with the SoundFont before the MIDI file
    soundfont = tmp_path / "piano.sf2"
    soundfont.write_bytes(b"RIFF")
    settings.soundfont = str(soundfont)
    calls = []

    def fake_run(command, capture_output, timeout, check):
        calls.append(command)
        render.write_wav(np.zeros(800, dtype=np.float32), tmp_path / "c.wav", 8000)

        class Done:
            returncode, stdout, stderr = 0, b"", b""
        return Done()

    from engine.core.platform import program_paths
    monkeypatch.setattr(program_paths.shutil, "which", lambda name: "/usr/bin/fluidsynth" if name == "fluidsynth" else None)
    monkeypatch.setattr(render.processes, "run", fake_run)
    _, note = render_listening_wav(midi, midi_path, tmp_path / "c.wav", settings, prefix=["bwrap", "--x"])
    assert "fluidsynth with the SoundFont piano.sf2" in note
    assert calls[0][:3] == ["bwrap", "--x", "/usr/bin/fluidsynth"]
    assert calls[0][-2:] == [str(soundfont), str(midi_path)] and "-F" in calls[0]
