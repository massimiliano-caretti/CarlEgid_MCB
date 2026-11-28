"""
MIDI files: reading, description, creation and listening (standard library + numpy + Pillow only).

  smf.py       Standard MIDI File reader / writer (formats 0 and 1, format 2 read as best effort), hardened
               against malformed and hostile files (bounds on size, tracks and events)
  theory.py    note names, General MIDI program and percussion names, key signatures, chord symbols
  analysis.py  notes paired from note-on / note-off, tempo map, bars and beats, the readable description
  score.py     the JSON score of the create_midi tool -> a MidiFile, with readable validation errors
  render.py    piano-roll PNG (Pillow) and a WAV rendering: a small numpy synthesizer, or fluidsynth with a
               soundfont when both are installed (optional, never installed by CarlEgid)
"""
