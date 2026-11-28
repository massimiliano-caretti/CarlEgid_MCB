"""
The "music" domain agent: for musicians and singers, singing first (the user sings; instruments later).

Offered on demand only (engine/domains/framework/on_demand.py): specific words of the field (estensione vocale, intonazione,
vocalizzi, solfeggio, karaoke, accordi, BPM, LUFS, MusicXML, ChordPro...), the music file formats (.musicxml, .mid,
.ly, .gp5, .cho, .rpp, .sf2, .lrc...) or "@music". Golden rule: keys, chords, tempos, intonation, ranges and
transpositions are computed by programs (engine/domains/arts/music, engine/formats/midi, engine/formats/notation, engine/formats/musician_files, ffmpeg,
Demucs, Basic Pitch, fpcalc), never by the model. Its own tools are in engine/domains/arts/music/tools/; the existing music
tools (create_score, create_midi, create_chord_sheet, convert_tablature, create_daw_project, instrument, audio_file,
generate_music, the voice tools) keep working in the main loop exactly as before and are also the agent's tools. One
simple read stays in the main loop as a keyword-only tool (music_theory: "trasponi questi accordi in Re").
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.arts.music.tools import AGENT_TOOLS, MusicTheoryTool  # noqa: F401  (main_tools: the .md)

ACOUSTID = OnlineService(
    "acoustid", "AcoustID / MusicBrainz (online song identification)",
    "identify a song from its audio fingerprint (the fingerprint is sent, never the audio)",
    consent=True, note="needs the user's own free AcoustID application key, kept in CarlEgid's secrets folder")

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
AGENT_PIP = "python -m pip install {name}   (in the agent's Python environment, agent.python_executable)"

AGENT = load_agent(
    Path(__file__).with_name("music.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "decoding recordings, practice tracks (Rubber Band "
                   "time-stretch / key change when the build has it), loudness (LUFS) and mastering, clean-up "
                   "chains", "LGPL-2.1+ / GPL-2.0+",
                   {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                    "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        Dependency("fluidsynth", "FluidSynth", PROGRAM, "fluidsynth", "real-instrument WAVs of MIDI files, warm-ups "
                   "and exercises with a SoundFont (a simple built-in synthesizer is used without it)", "LGPL-2.1+",
                   {"linux": "sudo apt install fluidsynth", "macos": "brew install fluid-synth",
                    "windows": "download the Windows zip from https://github.com/FluidSynth/fluidsynth/releases and "
                               "add its bin folder to PATH (or to tools.extra_program_dirs)"},
                   url="https://www.fluidsynth.org"),
        Dependency("soundfont", "MuseScore General SoundFont", PATH,
                   "~/.local/share/soundfonts/MuseScore_General.sf3", "the instrument sounds FluidSynth plays", "MIT",
                   {"any": "download https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/"
                           "MuseScore_General.sf3 (about 38 MB) into ~/.local/share/soundfonts/ (or set "
                           "midi.soundfont to another .sf2 / .sf3)"},
                   url="https://musescore.org/en/handbook/3/soundfonts-and-sfz-files"),
        Dependency("lilypond", "LilyPond", PROGRAM, "lilypond", "engraved PDF / PNG scores (create_score)",
                   "GPL-3.0+",
                   {"linux": "download the official binary from https://lilypond.org/download.html and unpack it "
                             "into ~/.local/opt (or: sudo apt install lilypond)",
                    "windows": "download the Windows zip from https://lilypond.org/download.html and unpack it into "
                               "%USERPROFILE%\\.local\\opt (its bin folder on PATH)",
                    "macos": "brew install lilypond"}, url="https://lilypond.org"),
        Dependency("musescore", "MuseScore", PROGRAM, "mscore|musescore|mscore4portable|musescore4|MuseScore4",
                   "engraving and conversions of .mscz scores (alternative to LilyPond)", "GPL-3.0",
                   {"linux": "flatpak install flathub org.musescore.MuseScore (or the AppImage of musescore.org)",
                    "windows": "winget install Musescore.Musescore", "macos": "brew install --cask musescore"},
                   url="https://musescore.org"),
        Dependency("fpcalc", "Chromaprint (fpcalc)", PROGRAM, "fpcalc", "audio fingerprints: duplicates offline, "
                   "song identification with AcoustID", "LGPL-2.1+",
                   {"linux": "sudo apt install libchromaprint-tools", "macos": "brew install chromaprint",
                    "windows": "download chromaprint-fpcalc (Windows x86_64) from https://acoustid.org/chromaprint "
                               "and put fpcalc.exe on PATH"}, url="https://acoustid.org/chromaprint"),
        Dependency("librosa", "librosa", ENGINE, "librosa", "pYIN pitch tracking (music.pitch_backend auto uses it "
                   "when installed; CarlEgid's YIN otherwise)", "ISC", {"any": ENGINE_PIP.format(name="librosa")},
                   url="https://librosa.org"),
        Dependency("parselmouth", "Praat (parselmouth)", ENGINE, "parselmouth", "voice measures: jitter, shimmer, "
                   "harmonics-to-noise ratio", "GPL-3.0+", {"any": ENGINE_PIP.format(name="praat-parselmouth")},
                   url="https://parselmouth.readthedocs.io"),
        Dependency("demucs", "Demucs", PYTHON, "demucs", "stem separation: vocals / drums / bass / other, karaoke "
                   "backing tracks (needs PyTorch, about 2 GB)", "MIT", {"any": AGENT_PIP.format(name="demucs")},
                   url="https://github.com/adefossez/demucs"),
        Dependency("demucs_model", "Demucs model htdemucs", PATH, "~/.cache/torch/hub/checkpoints/955717e8-8726e21a.th",
                   "the weights Demucs separates with (about 80 MB, downloaded once only with the user's OK)", "MIT",
                   {"any": "with the user's OK, once with the network on: python -m demucs -n htdemucs <any audio "
                           "file>   (in the agent's environment)"}, url="https://github.com/adefossez/demucs"),
        Dependency("basic_pitch", "Basic Pitch", PYTHON, "basic_pitch", "audio -> MIDI transcription (its model is "
                   "inside the package)", "Apache-2.0", {"any": AGENT_PIP.format(name="basic-pitch")},
                   url="https://github.com/spotify/basic-pitch"),
        Dependency("music21", "music21", PYTHON, "music21", "deeper score analysis in run_python scripts (roman "
                   "numerals, voice leading, counterpoint checks, braille music)", "BSD-3-Clause",
                   {"any": AGENT_PIP.format(name="music21")}, url="https://web.mit.edu/music21/"),
        Dependency("pretty_midi", "pretty_midi", PYTHON, "pretty_midi", "MIDI analysis in run_python scripts",
                   "MIT", {"any": AGENT_PIP.format(name="pretty_midi")}, url="https://github.com/craffel/pretty-midi"),
        Dependency("pedalboard", "Pedalboard", PYTHON, "pedalboard", "studio-quality effects in run_python scripts "
                   "(reverb, compressor, EQ, VST3 hosting)", "GPL-3.0", {"any": AGENT_PIP.format(name="pedalboard")},
                   url="https://github.com/spotify/pedalboard"),
        Dependency("noisereduce", "noisereduce", PYTHON, "noisereduce", "spectral-gating noise reduction in "
                   "run_python scripts", "MIT", {"any": AGENT_PIP.format(name="noisereduce")},
                   url="https://github.com/timsainb/noisereduce"),
        Dependency("torchcrepe", "torchcrepe", PYTHON, "torchcrepe", "CREPE neural pitch tracking in run_python "
                   "scripts (needs PyTorch)", "MIT", {"any": AGENT_PIP.format(name="torchcrepe")},
                   url="https://github.com/maxrmorrison/torchcrepe"),
        Dependency("essentia", "Essentia", PYTHON, "essentia", "music information retrieval in run_python scripts "
                   "(key, beats, chords, loudness)", "AGPL-3.0", {"linux": AGENT_PIP.format(name="essentia"),
                                                                    "macos": AGENT_PIP.format(name="essentia")},
                   url="https://essentia.upf.edu", oses=("linux", "macos")),
        Dependency("madmom", "madmom", PYTHON, "madmom", "beat / downbeat / chord recognition in run_python scripts "
                   "(its models are for NON-commercial use)", "BSD-3-Clause (code), CC BY-NC-SA 4.0 (models)",
                   {"any": "python -m pip install cython numpy && " + AGENT_PIP.format(name="madmom")},
                   url="https://github.com/CPJKU/madmom"),
        Dependency("audacity", "Audacity", PROGRAM, "audacity", "editing recordings by hand; its .aup3 projects are "
                   "read by inspect_file", "GPL-3.0",
                   {"linux": "sudo apt install audacity", "windows": "winget install Audacity.Audacity",
                    "macos": "brew install --cask audacity"}, url="https://www.audacityteam.org"),
        Dependency("ardour", "Ardour", PROGRAM, "ardour|ardour8|ardour7", "multitrack recording and mixing (Linux: "
                   "free distribution package; elsewhere Audacity / Reaper sessions are used)", "GPL-2.0+",
                   {"linux": "sudo apt install ardour"}, url="https://ardour.org", oses=("linux",)),
    ),
    online=(ACOUSTID,),
)
