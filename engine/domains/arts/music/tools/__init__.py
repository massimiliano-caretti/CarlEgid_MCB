"""
Tools of the "music" domain agent (engine/domains/arts/music/agent.py): every note, key, tempo, cent and LUFS value
is computed by engine/domains/arts/music (numpy) or by a free program (ffmpeg / Rubber Band, audio-separator, Basic Pitch, fpcalc), never
written by the model.

  music_theory      scales, chords, intervals, diatonic chords, key of a progression, chord transposition, Camelot,
                    fretboard, instrument ranges, the transposition that fits a melody into the singer's range
                    (also a keyword-only main-loop tool: "trasponi questi accordi in Re" needs no delegation)
  music_pitch       tuner / note reader of a recording: the notes sung or played with their cents
  music_voice       vocal range test (+ indicative voice type) and voice analysis (vibrato, stability, phrases, Praat)
  music_intonation  a recording compared note by note with its melody (MIDI / score / note list), with a chart
  music_analyse     key, tempo, chords and sections of a song; loudness (LUFS, true peak) through ffmpeg
  music_lyrics      metric syllables, metre, rhymes, singable-translation check, reading .lrc files
  music_profile     the singer's saved range (CarlEgid's data, per user): warm-ups and transpositions default to it
  music_create      warm-ups, ear training (+ checking the answers), sight-singing, click tracks, .lrc files,
                    transposed MIDI files / scores (MusicXML), data sonification (real data mapped to notes): new
                    files in the outputs folder
  music_audio       practice tracks (slower, another key, loops), mastering to a platform's loudness, clean-up / mix
                    chains, stems and karaoke backing tracks (separate_audio's core), audio -> MIDI (Basic Pitch)
  music_identify    Chromaprint fingerprints: duplicates offline; AcoustID / MusicBrainz online only with consent

Reads never change the source; writes go to the chat's outputs folder with names that replace nothing; programs run
in the task sandbox (network off).
"""

from __future__ import annotations

# Split by responsibility into: common, analyse, audio, create, identify, intonation, lyrics, pitch, profile,
# theory, voice, catalog. Every name of the old module stays importable from here: its imports, then its definitions
# (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.core.platform": ("processes",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "truncate"),
    "engine.domains.arts.music.tools.common": (
        "MAX_RESULT_CHARS", "WAV_SUFFIXES", "_MusicTool", "_agent", "_ffmpeg", "_json", "_output", "_outputs_folder",
        "_path", "_prefix", "_require", "_track", "_voice_range", "load_profile", "measure_loudness", "music_settings",
        "profile_path", "_run",
    ),
    "engine.domains.arts.music.tools.analyse": ("MusicAnalyseTool",),
    "engine.domains.arts.music.tools.audio": ("AUDIO_ACTIONS", "MusicAudioTool", "agent_python"),
    "engine.domains.arts.music.tools.create": ("CREATE_ACTIONS", "MusicCreateTool", "write_score_audio"),
    "engine.domains.arts.music.tools.identify": ("AUDIO_SUFFIXES", "MAX_IDENTIFY_FILES", "MusicIdentifyTool"),
    "engine.domains.arts.music.tools.intonation": ("MusicIntonationTool",),
    "engine.domains.arts.music.tools.lyrics": ("MusicLyricsTool",),
    "engine.domains.arts.music.tools.pitch": ("MusicPitchTool",),
    "engine.domains.arts.music.tools.profile": ("MusicProfileTool",),
    "engine.domains.arts.music.tools.theory": ("MusicTheoryTool", "THEORY_ACTIONS"),
    "engine.domains.arts.music.tools.voice": ("MusicVoiceTool",),
    "engine.domains.arts.music.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "shutil", "subprocess"))
