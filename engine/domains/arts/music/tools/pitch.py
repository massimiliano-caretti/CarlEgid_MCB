"""The MusicPitchTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.music.tools.common import _MusicTool, _json, _path, _track, music_settings


# --------------------------------------------------------------------------- #
# Voice
# --------------------------------------------------------------------------- #

class MusicPitchTool(_MusicTool):
    name = "music_pitch"
    group = "files"
    read_only = True
    path_scope = "file_read"
    description = ("Tuner and note reader of a recording of one voice or one instrument: the notes found with their "
                   "start, length and cents from equal temperament (relative to the music.reference_a4 setting), the "
                   "tuner reading of the longest held note, and the pitch track summary. Pitch tracking computed by "
                   "CarlEgid's code (estimates; not for chords or full mixes: use music_analyse for a song). Returns "
                   "JSON; changes nothing.")
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The recording: WAV / AIFF directly, FLAC / MP3 / OGG / M4A... "
                                                  "through ffmpeg"},
        "max_notes": {"type": "integer", "default": 80,
                      "description": "How many of the notes found are listed, clamped to 1-400 (0 = 80)"}}, "required": ["path"]}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.theory import note_name
        from engine.domains.arts.music import MusicError
        from engine.domains.arts.music.notes import segment
        from engine.domains.arts.music.pitch import midi_to_hz

        a4 = float(music_settings(context).reference_a4)
        track, _samples, _rate = _track(_path(arguments, context), context)
        notes = segment(track, a4)
        if not notes:
            raise MusicError("no stable pitch found: is it a single voice or instrument, loud enough?")
        longest = max(notes, key=lambda n: n.duration)
        hz = float(midi_to_hz(longest.midi + longest.cents / 100.0, a4))
        limit = max(1, min(400, int(arguments.get("max_notes") or 80)))
        result = {"pitch_track": track.to_dict(), "reference_a4": a4,
                  "tuner": {"note": note_name(longest.midi), "cents": round(longest.cents, 1),
                            "frequency_hz": round(hz, 2), "held_s": round(longest.duration, 2)},
                  "notes_found": len(notes), "notes": [n.to_dict() for n in notes[:limit]]}
        return ToolResult(_json(result))
