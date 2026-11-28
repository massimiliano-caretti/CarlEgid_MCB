"""
Music computations of the "music" domain agent (engine/domains/arts/music/agent.py, tools in
engine/domains/arts/music/tools/). Every number the agent reports about a voice or a song comes from here, never from the
model.

  pitch.py        fundamental frequency of a recording: CarlEgid's own YIN (numpy), or pYIN from librosa when
                  installed; frequency <-> MIDI note <-> cents
  notes.py        the sung notes found in a pitch track (stable regions)
  voice.py        vocal range, tessitura, indicative voice type, vibrato, stability, phrases and breaths
  intonation.py   a recording compared note by note with a target melody (MIDI, score or note list): cents sharp /
                  flat, chart
  harmony.py      scales, chords, intervals, diatonic chords, key of a chord list, Camelot wheel, fretboard, instrument
                  ranges, transposition fitted to a vocal range
  exercises.py    vocal warm-ups fitted to a range, ear-training and sight-singing exercises with their answer keys
  analysis.py     key, tempo (BPM) and chords of an audio file (chroma + onset envelope, numpy; librosa when installed)
  lyrics.py       syllables and metre (Italian metric syllables with synalepha, English), rhymes, singable
                  translation check, synced lyrics (.lrc)
  practice.py     ffmpeg / Rubber Band commands: slow down, change key, loop a section, click track, loudness (LUFS)
                  and mastering to a platform target, clean-up chains; Demucs stems, Basic Pitch, Chromaprint
  sonify.py       data sonification by parameter mapping: the peaks of a spectrum or a numeric series become notes
                  (x -> pitch in a key, intensity -> velocity and length), with the table of which point became
                  which note

The existing music readers / writers stay where they are and are reused: engine/formats/notation (scores), engine/formats/midi (SMF,
theory, rendering), engine/formats/musician_files (ChordPro, chords, tabs, DAW projects), engine/formats/audio (formats, tags, SoundFonts).
"""

from __future__ import annotations


class MusicError(ValueError):
    """A request the music computations cannot satisfy; the text says why (shown to the model)."""
