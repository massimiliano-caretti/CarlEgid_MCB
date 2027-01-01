"""The MusicVoiceTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.music.tools.common import _MusicTool, _json, _path, _require, _track, music_settings


class MusicVoiceTool(_MusicTool):
    name = "music_voice"
    group = "files"
    read_only = True
    path_scope = "file_read"
    description = ("Singing voice measured from a recording, computed by CarlEgid's pitch tracking (estimates). "
                   "action=range: vocal range test (the user sings slow scales or sirens from the lowest to the "
                   "highest comfortable note): lowest / highest held notes, tessitura and INDICATIVE voice types. "
                   "action=analysis: vibrato rate / extent, pitch stability and drift, phrase lengths and pauses, plus "
                   "Praat jitter / shimmer / HNR through parselmouth when installed (availability: see doctor / "
                   "capability discovery). Save a measured range with music_profile; to compare singing with a "
                   "melody use music_intonation. Returns JSON; changes nothing.")
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The singing recording (WAV / AIFF, other formats through ffmpeg)"},
        "action": {"type": "string", "enum": ["range", "analysis"], "default": "range",
                   "description": "range = vocal range test; analysis = vibrato, stability, phrasing (+ Praat)"}},
        "required": ["path"]}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import voice

        a4 = float(music_settings(context).reference_a4)
        track, samples, rate = _track(_path(arguments, context), context)
        if str(arguments.get("action") or "range") == "analysis":
            report = voice.analyse(track, a4, samples, rate)
            if "praat" not in report:
                report["praat"] = _require(context, ["parselmouth"]) or "not computed"
        else:
            measured = voice.vocal_range(track, a4)
            report = {"pitch_track": track.to_dict(), "range": measured.to_dict(),
                      "voice_types_indicative": voice.voice_types(measured.low, measured.high)[:3],
                      "note": "A voice type is decided by timbre, passaggi and comfort too: only a voice teacher "
                              "can confirm it. Save the range with music_profile to fit warm-ups and keys to it."}
        return ToolResult(_json(report))
