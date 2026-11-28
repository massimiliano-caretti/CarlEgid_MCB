"""The MusicAnalyseTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.music.tools.common import (
    WAV_SUFFIXES,
    _MusicTool,
    _ffmpeg,
    _json,
    _path,
    _prefix,
    _require,
    measure_loudness,
    music_settings,
)


# --------------------------------------------------------------------------- #
# Songs: audio analysis, lyrics
# --------------------------------------------------------------------------- #

class MusicAnalyseTool(_MusicTool):
    name = "music_analyse"
    group = "files"
    read_only = True
    path_scope = "file_read"
    description = ("Song analysis of an audio file, estimated by CarlEgid's code (numpy signal processing): key "
                   "(three best candidates, chroma + Krumhansl-Kessler profiles), tempo in BPM with the half / double "
                   "alternatives, triad chords over time, repeated sections (A / B...), and loudness (integrated "
                   "LUFS, true peak, loudness range) measured by ffmpeg loudnorm (EBU R128). Use it for a whole song; "
                   "for the notes of one voice or instrument use music_pitch, to change the audio use music_audio. "
                   "Reads WAV / AIFF directly, other formats and loudness through ffmpeg when installed "
                   "(availability: see doctor / capability discovery); only the first music.max_analysis_s seconds "
                   "are analysed (complete=false says so). Returns JSON; changes nothing. The results are estimates: "
                   "say so to the user.")
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "Audio file of the song (WAV / AIFF, or any format ffmpeg decodes)"},
        "what": {"type": "string", "enum": ["all", "key_tempo_chords", "loudness"], "default": "all",
                 "description": "What to measure: key, tempo, chords and sections; loudness; or both (all)"},
        "beats_per_chord": {"type": "number", "default": 2,
                            "description": "Length of the chord-detection window, in beats of the detected tempo"}},
        "required": ["path"]}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError, analysis
        from engine.domains.arts.music.pitch import load_audio

        settings = music_settings(context)
        path = _path(arguments, context)
        what = str(arguments.get("what") or "all")
        program = _ffmpeg(context)
        result: dict = {"file": path.name}
        if what in ("all", "key_tempo_chords"):
            if path.suffix.lower() not in WAV_SUFFIXES and not program:
                raise MusicError(_require(context, ["ffmpeg"]))
            prefix = _prefix(context, program, [path]) if program else None
            samples, rate, complete = load_audio(path, program, prefix, float(settings.max_analysis_s))
            result.update(analysis.analyse(samples, rate, float(arguments.get("beats_per_chord") or 2.0)))
            result["complete"] = complete
        if what in ("all", "loudness"):
            result["loudness"] = measure_loudness(path, context) if program else _require(context, ["ffmpeg"])
        return ToolResult(_json(result))
