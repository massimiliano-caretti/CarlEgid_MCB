"""
Input schemas and operation catalogues (engine/tools/framework/operations.py) of the two flat multi-action music tools,
music_audio and music_create: every first-level property is described here once, and each action's OperationSpec
names the properties that action reads (with its own defaults and bounds) and the ones it needs.

The value lists repeat constants of engine/domains/arts/music/practice.py and exercises.py (kept out of the import
path of the tool registration: they pull numpy); tests/unit/domains/arts/music/test_music_tool_schemas.py checks them.
"""

from __future__ import annotations

from engine.tools.framework.operations import OperationSpec

PLATFORMS = ("spotify", "youtube", "apple_music", "amazon_music", "tidal", "deezer", "soundcloud", "podcast",
             "ebu_r128", "atsc_a85")
AUDIO_FORMATS = ("wav", "flac", "mp3", "m4a", "ogg", "opus", "aiff")
WARM_UP_PATTERNS = ("five_note_scale", "arpeggio", "octave_jump", "sustain", "lip_trill")


def _object(properties: dict, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    return schema


# --------------------------------------------------------------------------- #
# music_audio
# --------------------------------------------------------------------------- #

_AUDIO_PATH = {"type": "string", "description": "The recording to read (WAV, FLAC, MP3, M4A, OGG... any format the "
                                                "program decodes); it is never changed"}
_FORMAT = {"type": "string", "enum": list(AUDIO_FORMATS),
           "description": "Format of the new file; omitted = the source's format when it is one of these, else wav"}
_PLATFORM = {"type": "string", "description": "Loudness target by platform: " + ", ".join(
    f"{name}" for name in PLATFORMS) + " (case, spaces and hyphens are normalised; lufs wins when both are given)"}
_LUFS = {"type": "number", "minimum": -40, "maximum": -5,
         "description": "Integrated loudness target in LUFS; omitted (and no platform) = the music.loudness_target_lufs "
                        "setting"}
_COMPRESS = _object({
    "threshold_db": {"type": "number", "minimum": -60, "maximum": 0, "default": -18, "description": "Threshold, dBFS"},
    "ratio": {"type": "number", "minimum": 1, "maximum": 20, "default": 3, "description": "Compression ratio (n:1)"},
    "attack_ms": {"type": "number", "minimum": 0.01, "maximum": 2000, "default": 10, "description": "Attack, ms"},
    "release_ms": {"type": "number", "minimum": 0.01, "maximum": 9000, "default": 120, "description": "Release, ms"},
    "makeup_db": {"type": "number", "minimum": 0, "maximum": 24, "default": 0, "description": "Make-up gain, dB"}})
_OPTIONS = {"type": "object", "description": "The clean-up / mix chain (ffmpeg filters, applied in this order: "
                                             "high-pass, low-pass, de-click, de-clip, denoise, EQ, compressor, "
                                             "reverb, limiter); at least one entry", "properties": {
    "highpass_hz": {"type": "number", "minimum": 10, "maximum": 1000, "description": "High-pass cut-off, Hz"},
    "lowpass_hz": {"type": "number", "minimum": 1000, "maximum": 22000, "description": "Low-pass cut-off, Hz"},
    "declick": {"type": "boolean", "description": "Remove clicks (ffmpeg adeclick)"},
    "declip": {"type": "boolean", "description": "Repair clipped peaks (ffmpeg adeclip)"},
    "denoise": {"type": "string", "enum": ["light", "medium", "strong"],
                "description": "FFT denoiser strength (afftdn: 6 / 12 / 20 dB of reduction)"},
    "eq": {"type": "array", "description": "Parametric EQ bands", "items": _object({
        "freq_hz": {"type": "number", "minimum": 20, "maximum": 20000, "description": "Centre frequency, Hz"},
        "gain_db": {"type": "number", "minimum": -24, "maximum": 24, "default": 0, "description": "Gain, dB"},
        "q": {"type": "number", "minimum": 0.1, "maximum": 20, "default": 1, "description": "Bandwidth as Q"}},
        ("freq_hz",))},
    "compress": {"anyOf": [_COMPRESS, {"type": "boolean"}],
                 "description": "Compressor: its settings, or true / {} for threshold -18 dB, ratio 3, attack 10 ms, "
                                "release 120 ms, no make-up"},
    "reverb": {"type": ["string", "boolean"],
               "description": "Simple echo-reverb (ffmpeg aecho): room, hall or plate; true = room"},
    "limit_db": {"type": "number", "minimum": -12, "maximum": 0, "description": "Limiter ceiling, dBFS"}}}

_AUDIO_PROPERTIES = {
    "tempo": {"type": "number", "maximum": 4, "default": 1,
              "description": "Speed factor, pitch kept (0.75 = 75% speed); 0.25-4, 0 = 1, other values refused"},
    "semitones": {"type": "number", "minimum": -24, "maximum": 24, "default": 0,
                  "description": "Key change in semitones, tempo kept"},
    "start": {"type": "number", "description": "Start of the section to keep, seconds"},
    "end": {"type": "number", "description": "End of the section to keep, seconds (after start)"},
    "repeat": {"type": "integer", "default": 1,
               "description": "How many times the start-end section is played, clamped to 1-50 (above 1 needs start "
                              "and end)"},
    "preserve_formants": {"type": "boolean", "default": False,
                          "description": "Keep the voice's formants when the key changes (Rubber Band engine only)"},
}

AUDIO_OPERATIONS = {
    "practice": OperationSpec(
        "Practice track: another speed (pitch kept), another key (tempo kept) and / or a looped section",
        _object({"path": _AUDIO_PATH, **_AUDIO_PROPERTIES, "format": _FORMAT}, ("path",))),
    "master": OperationSpec(
        "Two-pass loudness normalisation to a platform or LUFS target (true peak -1 dBTP), measured before and after",
        _object({"path": _AUDIO_PATH, "platform": _PLATFORM, "lufs": _LUFS, "format": _FORMAT}, ("path",))),
    "process": OperationSpec(
        "Clean-up / mix chain (options), optionally followed by loudness normalisation (platform or lufs)",
        _object({"path": _AUDIO_PATH, "options": _OPTIONS, "platform": _PLATFORM, "lufs": _LUFS, "format": _FORMAT},
                ("path", "options"))),
    "stems": OperationSpec("Demucs htdemucs separation into vocals, drums, bass and other (WAV files in a new folder)",
                           _object({"path": _AUDIO_PATH}, ("path",))),
    "karaoke": OperationSpec("Demucs two-stem separation: vocals and the backing track without them (WAV files)",
                             _object({"path": _AUDIO_PATH}, ("path",))),
    "to_midi": OperationSpec("Basic Pitch transcription of the audio into a MIDI file (automatic: check it by ear)",
                             _object({"path": _AUDIO_PATH}, ("path",))),
}

AUDIO_INPUT_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": list(AUDIO_OPERATIONS),
               "description": "What to make (the arguments each action reads: find_tools 'music_audio <action>')"},
    "path": _AUDIO_PATH,
    **_AUDIO_PROPERTIES,
    "platform": _PLATFORM,
    "lufs": _LUFS,
    "options": _OPTIONS,
    "format": _FORMAT,
}, "required": ["action", "path"]}


# --------------------------------------------------------------------------- #
# music_create
# --------------------------------------------------------------------------- #

_VOICE_RANGE = {"type": "string", "description": "The singer's range as low-high note names, e.g. A2-E4; omitted = "
                                                "the profile saved with music_profile"}
_SEED = {"type": "integer", "description": "Random seed to reproduce an exercise; omitted = a new random one (the "
                                          "result returns it)"}


def _filename(stem: str) -> dict:
    return {"type": "string", "default": stem,
            "description": "Stem of the new file names (a free name is chosen when it is taken)"}


def _tempo(bpm: float) -> dict:
    return {"type": "number", "default": bpm, "description": "Tempo of the exercise, beats per minute"}


_PATTERNS = {"type": "array", "items": {"type": "string", "enum": list(WARM_UP_PATTERNS)},
             "default": ["lip_trill", "five_note_scale", "arpeggio", "sustain"],
             "description": "Warm-up patterns, in order (sustain = messa di voce)"}
_KIND = {"type": "string", "enum": ["intervals", "chords", "scales", "melody", "dictation"], "default": "intervals",
         "description": "What the quiz asks to recognise (melody or dictation = a short melodic dictation)"}
_LINES = {"type": "array", "minItems": 1, "description": "The lyric lines with their start times",
          "items": _object({"time_s": {"type": "number", "description": "Start of the line, seconds"},
                            "text": {"type": "string", "description": "The line's text"}}, ("time_s",))}

_VALUES = {"type": "array", "items": {"type": "number"}, "description": "sonify: the data series (y values)"}
_PEAKS = {"type": "integer", "minimum": 0, "maximum": 64, "default": 12,
          "description": "sonify: the N most prominent peaks; 0 = every value"}
_BANDS = {"type": "string", "enum": ["auto", "up", "down"], "default": "auto",
          "description": "sonify: down = dips (transmittance)"}

CREATE_OPERATIONS = {
    "warm_up": OperationSpec(
        "Vocal warm-up fitted to the voice range: each pattern moves up by semitones and back, MIDI + WAV",
        _object({"voice_range": _VOICE_RANGE, "patterns": _PATTERNS, "tempo": _tempo(90),
                 "filename": _filename("warm_up")})),
    "ear_training": OperationSpec(
        "Ear-training quiz (MIDI + WAV, items 8 beats apart); the answer key goes to a separate JSON file",
        _object({"kind": _KIND,
                 "count": {"type": "integer", "default": 10,
                           "description": "Number of items, clamped to 1-30 (0 = 10)"},
                 "seed": _SEED,
                 "intervals": {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 12},
                               "description": "intervals kind: the sizes to draw from, in semitones (omitted = 1-12)"},
                 "direction": {"type": "string", "enum": ["ascending", "descending", "harmonic", "mixed"],
                               "default": "ascending", "description": "intervals kind: how the two notes are played"},
                 "key": {"type": "string", "default": "C major", "description": "melody kind: the key, e.g. A minor"},
                 "voice_range": {"type": "string", "description": "Note range of the items as low-high, e.g. C3-C5; "
                                                                  "omitted = G3-G5"},
                 "tempo": _tempo(80), "filename": {"type": "string", "description": "Stem of the new file names; "
                                                                                    "omitted = ear_training_<kind>"}})),
    "check_answers": OperationSpec(
        "Scores the user's answers against an ear-training answer key file",
        _object({"key_file": {"type": "string", "description": "The answer_key_file returned by ear_training"},
                 "answers": {"type": "array", "items": {"type": "string"},
                             "description": "The user's answers in item order (English or Italian names, or short "
                                            "forms such as M3)"}}, ("key_file",))),
    "sight_singing": OperationSpec(
        "Short diatonic melody to read and sing, tonic to tonic, with a 4-beat count-in (its notes are shown)",
        _object({"key": {"type": "string", "default": "C major", "description": "The key, e.g. G major, E minor"},
                 "voice_range": {"type": "string", "description": "low-high, e.g. A2-E4; the melody stays within 7 "
                                                                  "semitones of its middle; omitted = the saved "
                                                                  "profile, else C4-C5"},
                 "bars": {"type": "integer", "default": 4,
                          "description": "Bars of 4/4, clamped to 1-16 (0 = 4)"},
                 "seed": _SEED, "tempo": _tempo(72), "filename": _filename("sight_singing")})),
    "click_track": OperationSpec(
        "Metronome WAV with an accented first beat",
        _object({"bpm": {"type": "number", "maximum": 400, "default": 100,
                         "description": "Beats per minute, 20-400 (other values refused); 0 or omitted = tempo, "
                                        "else 100"},
                 "beats_per_bar": {"type": "integer", "default": 4,
                                   "description": "Beats per bar, clamped to 1-16 (0 = 4)"},
                 "bars": {"type": "integer", "default": 16, "description": "Bars, clamped to 1-500 (0 = 16)"},
                 "subdivision": {"type": "integer", "default": 1,
                                 "description": "Clicks per beat, clamped to 1-4 (0 = 1)"},
                 "filename": {"type": "string", "description": "Stem of the file name; omitted = click_<bpm>bpm"}})),
    "lrc": OperationSpec(
        "Synced-lyrics .lrc file from lines with their times (the lyrics come from the user or a licensed source)",
        _object({"lines": _LINES,
                 "title": {"type": "string", "description": "Song title ([ti:] tag)"},
                 "artist": {"type": "string", "description": "Artist ([ar:] tag)"},
                 "shift_s": {"type": "number", "default": 0, "description": "Seconds added to every time"},
                 "filename": {"type": "string", "description": "Stem of the file name; omitted = the title, else "
                                                               "lyrics"}}, ("lines",))),
    "transpose_file": OperationSpec(
        "Transposed copy of a MIDI file (.mid) or of a score (MusicXML + MIDI): by semitones or to a key",
        _object({"path": {"type": "string", "description": "The MIDI or score file (MusicXML, MuseScore, ABC...)"},
                 "semitones": {"type": "integer", "description": "Semitones up (negative = down); wins over to_key"},
                 "to_key": {"type": "string", "description": "Target key, e.g. Eb major"},
                 "key": {"type": "string", "description": "The file's current key, needed with to_key when the file "
                                                          "has no key signature"},
                 "filename": {"type": "string", "description": "Stem of the new file names; omitted = <source>_<+n>"}},
                ("path",))),
    "sonify": OperationSpec(
        "Parameter-mapping sonification of REAL data: peaks of a spectrum / x,y file or a numeric series become "
        "notes (x -> pitch in a key, intensity -> velocity and length), MIDI + WAV + the table of which point became "
        "which note",
        _object({"path": {"type": "string", "description": "A spectrum (CSV / TXT two columns x, y, JCAMP-DX, .spa, "
                                                           ".spc, OPUS); wins over values"},
                 "values": _VALUES, "x": {"type": "array", "items": {"type": "number"},
                                          "description": "The x of each value (omitted = 0, 1, 2...)"},
                 "peaks": _PEAKS, "bands": _BANDS,
                 "min_prominence": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.03,
                                    "description": "Smallest peak prominence kept, a share of the signal range"},
                 "key": {"type": "string", "default": "C major",
                         "description": "Tonic and scale of the notes, e.g. A minor pentatonic, D dorian"},
                 "voice_range": {"type": "string", "default": "C3-C6", "description": "Lowest-highest note"},
                 "log_x": {"type": "boolean", "default": False, "description": "Logarithmic x -> pitch"},
                 "reverse": {"type": "boolean", "default": False,
                             "description": "Play from the highest x down (an IR plot's order)"},
                 "instrument": {"type": "string", "default": "piano", "description": "General MIDI instrument"},
                 "tempo": _tempo(90), "title": {"type": "string", "description": "Title of the piece"},
                 "filename": _filename("sonification")})),
}

CREATE_INPUT_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": list(CREATE_OPERATIONS),
               "description": "What to create (the arguments each action reads: find_tools 'music_create <action>')"},
    "voice_range": {"type": "string", "description": "A note range low-high, e.g. A2-E4 (the singer's; omitted: the "
                                                     "saved profile)"},
    "patterns": {"type": "array", "items": {"type": "string", "enum": list(WARM_UP_PATTERNS)},
                 "description": "warm_up: patterns, in order"},
    "tempo": {"type": "number", "description": "Beats per minute"},
    "kind": {"type": "string", "enum": _KIND["enum"], "description": "ear_training: what the quiz asks"},
    "count": {"type": "integer", "description": "ear_training: number of items, 1-30"},
    "seed": {"type": "integer", "description": "Random seed to reproduce an exercise"},
    "intervals": {"type": "array", "items": {"type": "integer"}, "description": "ear_training: semitone sizes"},
    "direction": {"type": "string", "enum": ["ascending", "descending", "harmonic", "mixed"],
                  "description": "ear_training intervals: how the two notes are played"},
    "key": {"type": "string", "description": "A key, e.g. G major (transpose_file: the file's current key)"},
    "bars": {"type": "integer", "description": "Number of bars"},
    "key_file": {"type": "string", "description": "check_answers: the answer_key_file of ear_training"},
    "answers": {"type": "array", "items": {"type": "string"}, "description": "check_answers: the answers in order"},
    "bpm": {"type": "number", "description": "click_track: beats per minute, 20-400"},
    "beats_per_bar": {"type": "integer", "description": "click_track: beats per bar"},
    "subdivision": {"type": "integer", "description": "click_track: clicks per beat"},
    "lines": _LINES,
    "title": {"type": "string", "description": "Title"},
    "artist": {"type": "string", "description": "lrc: artist"},
    "shift_s": {"type": "number", "description": "lrc: seconds added to every time"},
    "path": {"type": "string", "description": "transpose_file: the MIDI or score file; sonify: the data file"},
    "semitones": {"type": "integer", "description": "transpose_file: semitones up (negative = down)"},
    "to_key": {"type": "string", "description": "transpose_file: the target key"},
    "values": _VALUES,
    "peaks": _PEAKS,
    "bands": _BANDS,
    "instrument": {"type": "string", "description": "sonify: General MIDI instrument"},
    "filename": {"type": "string", "description": "Stem of the new file names"},
}, "required": ["action"]}


# --------------------------------------------------------------------------- #
# music_theory
# --------------------------------------------------------------------------- #

FRETTED_TUNINGS = ("guitar", "ukulele", "baritone ukulele", "bass", "mandolin", "banjo")

_NOTE = "a note name with octave such as C4, F#3, Bb2 (or a MIDI number 0-127)"
_KEY = {"type": "string", "description": "A key, e.g. A minor, Bb major, F#m"}
_CHORDS = {"type": "array", "items": {"type": "string"}, "description": "Chord symbols, e.g. [\"C\", \"Am\", \"G7\"]"}
_SCALE = {"type": "string", "default": "major",
          "description": "Scale name: major, natural minor, harmonic minor, melodic minor, dorian, phrygian, lydian, "
                         "mixolydian, locrian, major / minor pentatonic, blues, major blues, whole tone, chromatic, "
                         "diminished (Italian names accepted)"}
_RANGE = "low-high note names, e.g. C4-D5"

THEORY_OPERATIONS = {
    "scale": OperationSpec("The spelled notes and steps of a scale on a tonic", _object({
        "tonic": {"type": "string", "default": "C", "description": "Tonic note name, e.g. D, Bb, F#"},
        "scale": _SCALE})),
    "chord": OperationSpec("The notes of a chord symbol", _object({
        "chord": {"type": "string", "description": "Chord symbol, e.g. C, Am, G7, Fmaj7, Dm7b5, Bb/D"}}, ("chord",))),
    "interval": OperationSpec("The interval between two notes (name, short form, semitones, direction)", _object({
        "from_note": {"type": "string", "description": f"First note: {_NOTE}"},
        "to_note": {"type": "string", "description": f"Second note: {_NOTE}"}}, ("from_note", "to_note"))),
    "diatonic": OperationSpec("The chords on each degree of a major or minor key", _object({
        "key": {**_KEY, "default": "C major"},
        "sevenths": {"type": "boolean", "default": False, "description": "Seventh chords instead of triads"}})),
    "key_of_chords": OperationSpec("The most likely keys of a chord progression",
                                   _object({"chords": _CHORDS}, ("chords",))),
    "transpose_chords": OperationSpec("Chord symbols transposed by semitones, or from one key to another", _object({
        "chords": _CHORDS,
        "semitones": {"type": "integer", "description": "Semitones up (negative = down); wins over the keys"},
        "from_key": {**_KEY, "description": "The current key (with to_key, or to spell the result)"},
        "to_key": {**_KEY, "description": "The target key"}})),
    "camelot": OperationSpec("The Camelot wheel code of a key and the keys that mix with it",
                             _object({"key": _KEY}, ("key",))),
    "fretboard": OperationSpec("Fret positions on each string of a chord, a note set or a scale", _object({
        "chord": {"type": "string", "description": "A chord symbol (first choice)"},
        "notes": {"type": "array", "items": {"type": "string"}, "description": "Note names (second choice)"},
        "tonic": {"type": "string", "default": "C", "description": "Scale tonic (used without chord and notes)"},
        "scale": _SCALE,
        "instrument": {"type": "string", "enum": list(FRETTED_TUNINGS), "default": "guitar",
                       "description": "Instrument with its standard tuning"},
        "frets": {"type": "integer", "default": 12, "description": "Frets shown, clamped to 1-24 (0 = 12)"}})),
    "instrument_range": OperationSpec(
        "The sounding range and written transposition of an instrument or voice, and the notes outside it", _object({
            "instrument": {"type": "string", "description": "e.g. violin, clarinet, alto sax, soprano voice (Italian "
                                                            "names accepted)"},
            "notes": {"type": "array", "items": {"type": "string"}, "description": f"Notes to check: {_NOTE}"}},
            ("instrument",))),
    "fit_key": OperationSpec("The transpositions that fit a song's melody into a voice range, best first", _object({
        "melody_range": {"type": "string", "description": f"The melody's range: {_RANGE}"},
        "melody_path": {"type": "string", "description": "MIDI or score file of the song (wins over melody_range)"},
        "part": {"type": ["string", "integer"], "description": "melody_path: which part, a 1-based number or a name"},
        "voice_range": {"type": "string", "description": f"The voice: {_RANGE}; omitted = the saved profile"},
        "key": {**_KEY, "description": "The song's key, to name the new keys (with melody_path, omitted = "
                                                "the file's key)"}})),
    "frequency": OperationSpec("The frequency of a note (relative to the music.reference_a4 setting)", _object({
        "note": {"type": "string", "default": "A4", "description": f"The note: {_NOTE}"}})),
}

THEORY_INPUT_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": list(THEORY_OPERATIONS),
               "description": "What to compute (the arguments each action reads: find_tools 'music_theory <action>')"},
    "tonic": {"type": "string", "description": "scale, fretboard: tonic note name, e.g. D, Bb"},
    "scale": {"type": "string", "description": "scale, fretboard: " + _SCALE["description"]},
    "key": {**_KEY, "description": "diatonic, camelot, fit_key: a key, e.g. A minor, Bb major, F#m"},
    "chord": {"type": "string", "description": "chord, fretboard: a chord symbol, e.g. Am, G7, Dm7b5"},
    "chords": {**_CHORDS, "description": "key_of_chords, transpose_chords: chord symbols"},
    "from_note": {"type": "string", "description": f"interval: the first note, {_NOTE}"},
    "to_note": {"type": "string", "description": "interval: the second note"},
    "note": {"type": "string", "description": "frequency: the note, e.g. A4"},
    "notes": {"type": "array", "items": {"type": "string"},
              "description": "fretboard: note names; instrument_range: the notes to check"},
    "semitones": {"type": "integer", "description": "transpose_chords: semitones up (negative = down)"},
    "from_key": {"type": "string", "description": "transpose_chords: the current key"},
    "to_key": {"type": "string", "description": "transpose_chords: the target key"},
    "sevenths": {"type": "boolean", "description": "diatonic: seventh chords instead of triads"},
    "instrument": {"type": "string", "description": "fretboard: guitar, ukulele, baritone ukulele, bass, mandolin, "
                                                    "banjo; instrument_range: an instrument or voice"},
    "frets": {"type": "integer", "description": "fretboard: frets shown, clamped to 1-24"},
    "melody_range": {"type": "string", "description": f"fit_key: the melody's range, {_RANGE}"},
    "melody_path": {"type": "string", "description": "fit_key: MIDI or score file of the song (its melody range)"},
    "part": {"type": ["string", "integer"], "description": "fit_key with melody_path: which part"},
    "voice_range": {"type": "string", "description": f"fit_key: the voice, {_RANGE}; omitted = the saved profile"},
}, "required": ["action"]}
