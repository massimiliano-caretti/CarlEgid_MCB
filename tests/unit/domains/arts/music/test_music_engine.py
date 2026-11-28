"""
engine/domains/arts/music, the computations of the "music" domain agent, on small synthetic fixtures whose true values are known
by construction (a sine of 220 Hz is A3; a tone 40 cents sharp is 40 cents sharp; Dante's lines are endecasillabi):

  pitch / notes / voice   YIN accuracy, note segmentation, held range, indicative voice types, vibrato rate / extent,
                          phrases
  intonation              offset and octave found, sharp / flat / in tune / not sung per note, chart PNG
  harmony                 scales spelled, chords, intervals, diatonic chords, key of a progression, Camelot,
                          fretboard, instrument ranges, the transposition fitting a voice
  melody / transpose      note lists, MIDI and MusicXML melodies (tempo, top line, part), transposed copies
  exercises               warm-ups inside the range, reproducible ear training, answers checked, sight-singing
  analysis                key, tempo and chords of a synthetic progression
  lyrics                  Italian metric syllables (synalepha, tronca), rhyme schemes, LRC read / write
  practice                ffmpeg filter chains, loudness parsing and targets, click track, fingerprint similarity,
                          Demucs model location and commands
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from engine.domains.arts.music import MusicError

RATE = 16000


def tone(midi: float, seconds: float, cents: float = 0.0, vibrato_cents: float = 0.0, rate: int = RATE) -> np.ndarray:
    from engine.domains.arts.music.pitch import midi_to_hz

    t = np.arange(int(rate * seconds)) / rate
    frequency = float(midi_to_hz(midi)) * 2 ** (cents / 1200)
    phase = 2 * np.pi * np.cumsum(frequency * 2 ** (vibrato_cents * np.sin(2 * np.pi * 5.5 * t) / 1200)) / rate
    return (0.4 * np.sin(phase) + 0.1 * np.sin(2 * phase)).astype(np.float32)


def silence(seconds: float, rate: int = RATE) -> np.ndarray:
    return np.zeros(int(rate * seconds), dtype=np.float32)


def write_wav(path: Path, samples: np.ndarray, rate: int = RATE) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return path


# --------------------------------------------------------------------------- #
# Pitch, notes, voice
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("hz", [82.41, 220.0, 440.0, 659.26, 987.77])
def test_yin_finds_the_frequency_within_three_cents(hz):
    from engine.domains.arts.music.pitch import track_samples

    t = np.arange(RATE) / RATE
    track = track_samples(np.sin(2 * np.pi * hz * t), RATE, "builtin")
    found = np.nanmedian(track.f0)
    assert abs(1200 * np.log2(found / hz)) < 3.0
    assert track.backend == "CarlEgid YIN" and track.voiced.mean() > 0.9


def test_silence_is_unvoiced_and_conversions():
    from engine.domains.arts.music.pitch import hz_to_midi, midi_to_hz, nearest_note, track_samples

    track = track_samples(np.concatenate([tone(57, 0.5), silence(0.5)]), RATE)
    assert np.isnan(track.f0[-20:]).all()
    assert float(hz_to_midi(440.0)) == 69.0 and round(float(midi_to_hz(60)), 2) == 261.63
    assert nearest_note(445.0) == (69, 19.6)
    assert round(float(midi_to_hz(69, 442.0)), 1) == 442.0
    with pytest.raises(MusicError):
        nearest_note(0)


def test_the_track_hop_is_the_real_hop_of_the_samples():
    from engine.domains.arts.music.notes import segment
    from engine.domains.arts.music.pitch import track_samples

    # 22.05 kHz: a 10 ms hop is 220.5 samples, 220 are used; the note times must follow the real hop
    rate = 22050
    track = track_samples(np.concatenate([silence(1.0, rate), tone(60, 4.0, rate=rate)]), rate, "builtin")
    assert track.hop_s == pytest.approx(220 / 22050)
    assert track.hop_s == pytest.approx(track.times[1] - track.times[0])
    note = segment(track)[0]
    assert note.end == pytest.approx(5.0, abs=0.05)


def test_notes_and_held_range():
    from engine.domains.arts.music.notes import segment
    from engine.domains.arts.music.pitch import track_samples
    from engine.domains.arts.music.voice import vocal_range, voice_types

    audio = np.concatenate([tone(48, 0.8), silence(0.3), tone(55, 0.8, cents=30), silence(0.3), tone(67, 0.8),
                            silence(0.3), tone(72, 0.08)])                # the last blip is too short to count
    track = track_samples(audio, RATE)
    notes = segment(track)
    assert [n.midi for n in notes] == [48, 55, 67]
    assert abs(notes[1].cents - 30) < 4
    measured = vocal_range(track)
    assert (measured.low, measured.high, measured.notes_held) == (48, 67, 3)
    assert measured.to_dict()["lowest_held"] == "C3" and measured.to_dict()["highest_held"] == "G4"
    ranked = voice_types(48, 67)
    assert {ranked[0]["type"], ranked[1]["type"]} == {"baritone", "tenor"} and ranked[-1]["type"] == "soprano"
    with pytest.raises(MusicError):
        vocal_range(track_samples(silence(1.0) + 1e-9, RATE))


def test_vibrato_stability_phrases():
    from engine.domains.arts.music import voice
    from engine.domains.arts.music.pitch import track_samples

    audio = np.concatenate([tone(57, 1.5, vibrato_cents=50), silence(0.5), tone(60, 1.5)])
    report = voice.analyse(track_samples(audio, RATE))
    per_note = {v["note"]: v for v in report["vibrato"]["per_note"]}
    assert per_note["A3"]["present"] and 5.0 <= per_note["A3"]["rate_hz"] <= 6.0
    assert 35 <= per_note["A3"]["extent_cents"] <= 60
    assert not per_note["C4"]["present"]
    assert report["phrasing"]["phrases"] == 2 and 1.3 <= report["phrasing"]["longest_phrase_s"] <= 1.7
    assert report["stability"]["median_abs_drift_cents"] < 10


# --------------------------------------------------------------------------- #
# Intonation
# --------------------------------------------------------------------------- #

def test_intonation_note_by_note(tmp_path):
    from engine.domains.arts.music import intonation
    from engine.domains.arts.music.melody import parse_note_list
    from engine.domains.arts.music.pitch import track_samples

    melody = parse_note_list("C4:1 D4:1 E4:1 F4:1 r:1 G4:2", bpm=120)
    # sung an octave lower, 0.7 s late: D 40 cents sharp, E 35 flat, F a whole tone wrong (G), G missing
    audio = np.concatenate([silence(0.7), tone(48, 0.5), tone(50, 0.5, 40), tone(52, 0.5, -35), tone(55, 0.5),
                            silence(1.6)])
    result = intonation.compare(track_samples(audio, RATE), melody, tolerance=25)
    verdicts = [n["verdict"] for n in result["notes"]]
    assert verdicts == ["in tune", "sharp", "flat", "wrong note", "not sung"]
    assert result["notes"][3]["sung"] == "G3"
    summary = result["summary"]
    assert summary["octave_shift"] == -12 and abs(summary["offset_s"] - 0.7) < 0.06
    assert summary["in_tune_percent"] == 25.0 and summary["not_sung"] == 1
    assert abs(result["notes"][1]["cents"] - 40) < 4 and abs(result["notes"][2]["cents"] + 35) < 4
    chart = intonation.chart(result["_results"], tmp_path / "chart.png", 25)
    assert chart.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_intonation_given_offset_and_errors():
    from engine.domains.arts.music import intonation
    from engine.domains.arts.music.melody import parse_note_list
    from engine.domains.arts.music.pitch import track_samples

    melody = parse_note_list("A4:2", bpm=60)
    track = track_samples(np.concatenate([silence(1.0), tone(69, 2.0, 10)]), RATE)
    result = intonation.compare(track, melody, offset_s=1.0)
    assert result["summary"]["offset_s"] == 1.0 and result["notes"][0]["verdict"] == "in tune"
    with pytest.raises(MusicError):
        intonation.compare(track_samples(silence(1.0), RATE), melody)
    with pytest.raises(MusicError):
        parse_note_list("C4:x")
    with pytest.raises(MusicError):
        parse_note_list("r:1")


# --------------------------------------------------------------------------- #
# Harmony
# --------------------------------------------------------------------------- #

def test_scales_chords_intervals():
    from engine.domains.arts.music import harmony

    assert harmony.scale_notes("F", "major")["notes"] == ["F", "G", "A", "Bb", "C", "D", "E"]
    assert harmony.scale_notes("F#", "major")["notes"][-1] == "E#"
    assert harmony.scale_notes("Eb", "harmonic minor")["notes"] == ["Eb", "F", "Gb", "Ab", "Bb", "Cb", "D"]
    assert harmony.scale_notes("D", "dorica")["notes"] == ["D", "E", "F", "G", "A", "B", "C"]
    assert harmony.scale_notes("A", "minor pentatonic")["notes"] == ["A", "C", "D", "E", "G"]
    assert harmony.chord_notes("Dm7b5")["notes"] == ["D", "F", "Ab", "C"]
    assert harmony.chord_notes("G7")["pitches"] == ["G4", "B4", "D5", "F5"]
    interval = harmony.interval("C4", "G5")
    assert interval["semitones"] == 19 and interval["name"] == "perfect fifth + 1 octave"
    assert harmony.interval("E4", "C4")["direction"] == "down"
    octave = harmony.interval("C4", "C5")
    assert octave["name"] == "octave" and octave["short"] == "P8"
    assert harmony.range_check("bass voice", [])["written_transposition_semitones"] == 0       # bass clef, at pitch
    assert harmony.range_check("tenor voice", [])["written_transposition_semitones"] == 12     # octave treble clef
    with pytest.raises(MusicError):
        harmony.scale_name("klingon")
    with pytest.raises(MusicError):
        harmony.chord_notes("hello")


def test_keys_camelot_diatonic_transposition():
    from engine.domains.arts.music import harmony

    chords = [row["chord"] for row in harmony.diatonic_chords("C major")["chords"]]
    assert chords == ["C", "Dm", "Em", "F", "G", "Am", "Bdim"]
    minor = harmony.diatonic_chords("A minor", sevenths=True)
    assert [row["numeral"] for row in minor["chords"]][:2] == ["i", "iiø"] and minor["harmonic_minor_dominant"] == "E7"
    assert harmony.camelot("A minor")["camelot"] == "8A" and harmony.camelot("C")["camelot"] == "8B"
    assert harmony.camelot("F#m")["camelot"] == "11A" and harmony.camelot("Db")["camelot"] == "3B"
    assert {c["key"] for c in harmony.camelot("8A" and "A minor")["compatible"]} == {"C major", "E minor", "D minor"}
    assert harmony.key_of_chords(["G", "D", "Em", "C", "G"])["best"][0]["key"] == "G major"
    moved = harmony.transpose_chords(["Am", "F", "C", "G"], from_key="A minor", to_key="E minor")
    assert moved["chords"] == ["Em", "C", "G", "D"] and moved["semitones"] == -5
    assert harmony.transpose_chords(["Bb", "F/A"], semitones=2)["chords"] == ["C", "G/B"]


def test_fit_transposition_fretboard_ranges():
    from engine.domains.arts.music import harmony

    fit = harmony.fit_transposition(60, 74, 48, 67, key="C major")       # C4-D5 melody, C3-G4 voice
    assert fit["best"][0]["semitones_outside_the_voice"] == 0 and -12 <= fit["best"][0]["semitones"] <= -7
    assert fit["same_key_options"][0]["semitones"] == -12 and fit["same_key_options"][0]["new_key"] == "C"
    narrow = harmony.fit_transposition(55, 79, 48, 67)
    assert not narrow["fits_at_all"] and narrow["best"][0]["semitones_outside_the_voice"] == 5
    board = harmony.fretboard({0, 4, 7}, "guitar", 5)
    assert board["strings_high_to_low"][0] == {"string": "E4", "frets": [0, 3]}
    assert board["strings_high_to_low"][-1] == {"string": "E2", "frets": [0, 3]}
    check = harmony.range_check("violino", [55, 54, 100])
    assert check["instrument"] == "violin" and check["notes_out_of_range"] == ["F#3"] and not check["fits"]
    assert harmony.range_check("clarinet", [])["written_transposition_semitones"] == 2


# --------------------------------------------------------------------------- #
# Melodies and transposition of files
# --------------------------------------------------------------------------- #

def _score_dict():
    return {"tempo": 120, "key": "C major",
            "tracks": [{"name": "Voice", "instrument": "piano", "sequence": "C4:1 D4:1 E4:2"},
                       {"name": "Drums", "instrument": "drums", "notes": [{"pitch": "kick", "start": 0, "duration": 1}]}]}


def test_melody_from_midi_and_musicxml(tmp_path):
    from engine.formats.midi.score import parse_score, score_to_midi
    from engine.formats.midi.smf import write_midi
    from engine.domains.arts.music.melody import load, parse_range
    from engine.formats.notation.convert import from_json
    from engine.formats.notation.musicxml import write_musicxml

    write_midi(score_to_midi(parse_score(_score_dict())), tmp_path / "song.mid")
    melody = load(tmp_path / "song.mid")
    assert [(round(n.start, 3), n.midi) for n in melody.notes] == [(0.0, 60), (0.5, 62), (1.0, 64)]
    assert melody.summary()["range"] == "C4-E4" and melody.key == "C major"
    score = from_json({**_score_dict(), "tracks": [{**_score_dict()["tracks"][0], "lyrics": "la la la"}]})
    (tmp_path / "song.musicxml").write_text(write_musicxml(score), encoding="utf-8")
    melody = load(tmp_path / "song.musicxml", bpm=60)
    assert [(n.start, n.duration, n.lyric) for n in melody.notes] == [(0.0, 1.0, "la"), (1.0, 1.0, "la"),
                                                                       (2.0, 2.0, "la")]
    assert parse_range("E4-A2") == (45, 64)
    for bad in ("song.txt", "nope.mid"):
        if bad == "song.txt":
            (tmp_path / bad).write_text("x", encoding="utf-8")
        with pytest.raises(MusicError):
            load(tmp_path / bad)
    with pytest.raises(MusicError):
        load(tmp_path / "song.mid", part="violin")


def test_transpose_midi_and_score():
    from engine.formats.midi.analysis import Timing, extract_notes
    from engine.formats.midi.score import parse_score, score_to_midi
    from engine.domains.arts.music.transpose import moved_key, transpose_midi, transpose_score
    from engine.formats.notation.convert import from_json

    midi = score_to_midi(parse_score(_score_dict()))
    moved, count = transpose_midi(midi, 3)
    notes = extract_notes(moved)
    assert count == 3 and sorted(n.pitch for n in notes if not n.drums) == [63, 65, 67]
    assert [n.pitch for n in notes if n.drums] == [36]                          # drums never move
    assert Timing(moved).keys[0][1] == (-3, False)                              # Eb major, not D# major
    assert sorted(n.pitch for n in extract_notes(midi) if not n.drums) == [60, 62, 64]   # the source is untouched
    score = transpose_score(from_json(_score_dict()), -2)
    assert [n.pitches for n in score.parts[0].notes] == [(58,), (60,), (62,)]
    assert moved_key(0, False, 1) == -5 and moved_key(0, True, 2) == 2
    with pytest.raises(MusicError):
        transpose_midi(midi, 70)


# --------------------------------------------------------------------------- #
# Exercises
# --------------------------------------------------------------------------- #

def test_warm_up_stays_in_the_range():
    from engine.formats.midi.score import parse_score
    from engine.domains.arts.music.exercises import warm_up

    score, plan = warm_up(48, 67)
    pitches = [n["pitch"] for n in score["tracks"][0]["notes"]]
    assert min(pitches) >= 50 and max(pitches) <= 65                         # 2 semitones of margin each side
    assert [p["pattern"] for p in plan] == ["lip_trill", "five_note_scale", "arpeggio", "sustain"]
    assert parse_score(score).tracks
    with pytest.raises(MusicError):
        warm_up(60, 64)
    with pytest.raises(MusicError):
        warm_up(48, 67, ["shouting"])


def test_ear_training_reproducible_and_checked():
    from engine.formats.midi.score import parse_score
    from engine.domains.arts.music.exercises import check, ear_training, sight_singing

    first = ear_training("intervals", 6, seed=42)
    again = ear_training("intervals", 6, seed=42)
    assert first[1] == again[1] and first[2] == 42 and parse_score(first[0])
    answers = first[1]
    replies = [answers[0]["short"], answers[1]["italian"], str(answers[2]["semitones"]), "nonsense"]
    result = check(answers, replies)
    assert result["score"] == "3/6" and [i["correct"] for i in result["items"]][:4] == [True, True, True, False]
    wrong_case = {"answer": "major third", "short": "M3", "semitones": 4}
    assert not check([wrong_case], ["m3"])["items"][0]["correct"]              # m3 is the minor third
    chords = ear_training("chords", 4, seed=1)[1]
    assert check(chords, [c["answer"] for c in chords])["percent"] == 100.0
    minor = {"answer": "minor", "short": "min"}
    assert [item["correct"] for item in check([minor] * 3, ["m", "M", "minore"])["items"]] == [True, False, True]
    for kind in ("scales", "melody"):
        assert parse_score(ear_training(kind, 2, seed=3)[0])
    with pytest.raises(MusicError):
        ear_training("smells")
    score, sequence, seed = sight_singing("F major", 60, 72, bars=4, seed=5)
    assert parse_score(score) and sequence[0].startswith("F") and sequence[-1].startswith("F") and seed == 5
    assert all(60 <= n["pitch"] <= 72 for n in score["tracks"][0]["notes"])


# --------------------------------------------------------------------------- #
# Audio analysis
# --------------------------------------------------------------------------- #

def test_key_tempo_chords_of_a_progression():
    from engine.domains.arts.music.analysis import analyse
    from engine.domains.arts.music.pitch import midi_to_hz

    rate, beat = 22050, 0.6                                                    # 100 BPM
    pieces = []
    for chord in [[48, 52, 55], [43, 47, 50], [45, 48, 52], [41, 45, 48]] * 5:
        t = np.arange(int(rate * beat * 2)) / rate
        x = sum(0.2 * np.sin(2 * np.pi * float(midi_to_hz(p)) * t) + 0.08 * np.sin(4 * np.pi * float(midi_to_hz(p)) * t)
                for p in chord + [chord[0] + 12])                              # a fundamental and a harmonic
        for b in range(2):
            start, n = int(b * beat * rate), int(0.03 * rate)
            x[start:start + n] += np.random.RandomState(b).randn(n) * np.exp(-np.arange(n) / 200)
        pieces.append(x)
    result = analyse(np.concatenate(pieces) / 4, rate)
    assert abs(result["tempo"]["bpm"] - 100) < 3
    assert {"C major", "A minor"} & {k["key"] for k in result["key"][:2]}
    assert [c["chord"] for c in result["chord_timeline"][:4]] == ["C", "G", "Am", "F"]
    with pytest.raises(MusicError):
        analyse(np.zeros(1000, dtype=np.float32), rate)


# --------------------------------------------------------------------------- #
# Lyrics
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("line, count, joins", [
    ("Nel mezzo del cammin di nostra vita", 11, 0), ("mi ritrovai per una selva oscura", 11, 1),
    ("ché la diritta via era smarrita", 11, 1), ("Sempre caro mi fu quest'ermo colle", 11, 0),
    ("Il cinque maggio", 5, 0), ("La donzelletta vien dalla campagna", 11, 0),
])
def test_italian_metric_syllables(line, count, joins):
    from engine.domains.arts.music.lyrics import italian_line

    row = italian_line(line)
    assert row["metric_syllables"] == count and len(row["synalephas"]) == joins


def test_italian_words_endings_and_rhymes():
    from engine.domains.arts.music.lyrics import analyse, italian_line, italian_rhyme, italian_syllables

    assert [italian_syllables(w) for w in ("ciao", "acqua", "paùra", "poeta", "piede", "via")] == [2, 2, 3, 3, 2, 2]
    assert italian_line("e vidi la città")["ending"] == "tronca" and italian_line("e vidi la città")[
        "metric_syllables"] == 7                                                 # settenario tronco
    assert italian_line("ei fu siccome immòbile")["ending"] == "sdrucciola"
    assert italian_rhyme("amore") == italian_rhyme("cuore") == "ore" and italian_rhyme("città") == "a"
    text = "Nel mezzo del cammin di nostra vita\nmi ritrovai per una selva oscura\nché la diritta via era smarrita"
    assert analyse(text, "it")["stanzas"][0]["scheme"] == "ABA"
    english = analyse("I see the light tonight\nInto the night we fly\nShining so bright\nHigh in the sky", "en")
    assert english["stanzas"][0]["scheme"] == "ABAB"


def test_translation_and_lrc():
    from engine.domains.arts.music.lyrics import compare_translation, format_time, parse_lrc, write_lrc

    compared = compare_translation("Nel mezzo del cammin di nostra vita", "Midway upon the journey of our life",
                                   "it", "en")
    assert compared["lines"][0]["original_syllables"] == 11 and compared["lines"][0]["translation_syllables"] == 10
    parsed = parse_lrc("[ti:Song]\n[offset:500]\n[00:12.00][01:02.50]Hello\n[00:15.30]World\nnot a line")
    assert [(l["time_s"], l["text"]) for l in parsed["lines"]] == [(11.5, "Hello"), (14.8, "World"), (62.0, "Hello")]
    text = write_lrc([{"time_s": 75.456, "text": "b"}, {"time_s": 3, "text": "a"}], title="T", shift_s=-1)
    assert text.splitlines()[-2:] == ["[00:02.00]a", "[01:14.46]b"] and "[ti:T]" in text
    assert format_time(3600) == "60:00.00"
    with pytest.raises(MusicError):
        parse_lrc("no timing here")
    with pytest.raises(MusicError):
        write_lrc([{"text": "x"}])


# --------------------------------------------------------------------------- #
# Practice / production helpers
# --------------------------------------------------------------------------- #

def test_tempo_pitch_and_process_filters():
    from engine.domains.arts.music import practice

    chain, engine = practice.tempo_pitch_filters(frozenset({"rubberband"}), 0.75, 2)
    assert chain == ["rubberband=tempo=0.750000:pitch=1.122462:pitchq=quality"] and "Rubber Band" in engine
    chain, engine = practice.tempo_pitch_filters(frozenset(), 0.3, 0)
    assert chain[1:] == ["atempo=0.5", "atempo=0.600000"] and "atempo" in engine
    assert practice.tempo_pitch_filters(frozenset(), 1.0, 0) == ([], "none")
    with pytest.raises(MusicError):
        practice.tempo_pitch_filters(frozenset(), 5.0, 0)
    available = frozenset({"highpass", "afftdn", "equalizer", "acompressor", "alimiter", "adeclick", "aecho"})
    chain = practice.process_filters({"highpass_hz": 80, "denoise": "medium", "eq": [{"freq_hz": 3000, "gain_db": 2}],
                                      "compress": {}, "limit_db": -1}, available)
    assert chain[0] == "highpass=f=80" and chain[1] == "afftdn=nr=12:nf=-40" and chain[3].startswith("acompressor=")
    for bad in ({}, {"denoise": "max"}, {"eq": [{"gain_db": 3}]}, {"highpass_hz": 5}):
        with pytest.raises(MusicError):
            practice.process_filters(bad, available)
    with pytest.raises(MusicError):
        practice.process_filters({"declip": True}, available)                   # this build lacks adeclip
    command, _engine = practice.practice_command("ffmpeg", Path("in.wav"), Path("out.wav"), frozenset(), 1.0, 0,
                                                 2.0, 4.0, 3)
    assert "-n" in command and "aloop=loop=2:size=88201" in command[command.index("-af") + 1]
    with pytest.raises(MusicError):
        practice.practice_command("ffmpeg", Path("in.wav"), Path("out.wav"), frozenset(), repeat=2)


def test_loudness_targets_and_parsing():
    from engine.domains.arts.music import practice

    assert practice.platform_target("Apple Music", None, -14)[0] == -16.0
    assert practice.platform_target(None, -9, -14) == (-9.0, "-9 LUFS")
    assert practice.platform_target(None, None, -14)[0] == -14.0
    with pytest.raises(MusicError):
        practice.platform_target("myspace", None, -14)
    stderr = ('[Parsed_loudnorm_0 @ 0x1]\n{\n "input_i" : "-25.62",\n "input_tp" : "-1.08",\n "input_lra" : "1.00",\n'
              ' "input_thresh" : "-35.62",\n "target_offset" : "0.10"\n}\n')
    measured = practice.parse_loudnorm(stderr)
    assert practice.loudness_report(measured)["integrated_lufs"] == -25.62
    assert "measured_I=-25.62" in practice.normalise_filter(measured, -14)
    with pytest.raises(MusicError):
        practice.parse_loudnorm("nothing")
    assert practice.measure_command("ffmpeg", Path("a.wav"), -14, ["highpass=f=80"])[7].startswith(
        "highpass=f=80,loudnorm=I=-14")


def test_click_track_fingerprints_and_demucs(tmp_path, monkeypatch):
    from engine.domains.arts.music import practice

    info = practice.click_track(tmp_path / "click.wav", 120, 4, 2)
    with wave.open(str(tmp_path / "click.wav")) as handle:
        assert abs(handle.getnframes() / handle.getframerate() - info["duration_s"]) < 0.01
    assert info["duration_s"] == 4.25
    a = [int(x) for x in np.random.RandomState(7).randint(0, 2 ** 32, 60, dtype=np.int64)]
    assert practice.fingerprint_similarity(a, a) == 1.0
    assert practice.fingerprint_similarity([0, 0, 0] + a, a) == 1.0                  # found at its offset
    assert practice.fingerprint_similarity(a, [x ^ 0xFFFFFFFF for x in a]) < 0.6
    assert practice.fingerprint_similarity([1, 2], a) == 0.0
    monkeypatch.setenv("TORCH_HOME", str(tmp_path / "torch"))
    assert not practice.demucs_model_present()
    (tmp_path / "torch" / "hub" / "checkpoints").mkdir(parents=True)
    (tmp_path / "torch" / "hub" / "checkpoints" / practice.DEMUCS_SIGNATURE).write_bytes(b"x")
    assert practice.demucs_model_present()
    command = practice.demucs_command("/env/bin/python", Path("song.mp3"), tmp_path, True)
    assert command[:5] == ["/env/bin/python", "-m", "demucs", "-n", "htdemucs"] and "--two-stems=vocals" in command
    assert practice.basic_pitch_command("py", Path("a.wav"), tmp_path)[-2:] == [str(tmp_path), "a.wav"]
    assert practice.parse_fpcalc('{"duration": 3.0, "fingerprint": "AQAA"}')["fingerprint"] == "AQAA"
    with pytest.raises(MusicError):
        practice.parse_fpcalc("ERROR")
