"""The MusicIntonationTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.music.tools.common import _MusicTool, _json, _outputs_folder, _path, _track, music_settings


class MusicIntonationTool(_MusicTool):
    name = "music_intonation"
    group = "files"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("path", "target")
    description = ("Intonation check of a sung (or played) recording against its melody, note by note: cents sharp "
                   "/ flat per note, in-tune percentage, tendency, worst notes, octave-tolerant (a melody sung an "
                   "octave lower still counts). The melody comes from target (a MIDI or score file: MusicXML, "
                   "MuseScore, ABC...) or from notes ('C4:1 D4:1 E4:2' at bpm). Pitch tracking and the alignment are "
                   "computed by CarlEgid's code (estimates). Also draws a PNG chart into the outputs folder (a new "
                   "name, nothing replaced). For the notes of a recording without a reference use music_pitch.")
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The singing recording (WAV / AIFF, other formats through ffmpeg)"},
        "target": {"type": "string", "description": "MIDI or score file of the melody (wins over notes)"},
        "part": {"type": ["string", "integer"], "description": "target: which part / track, a 1-based number or a "
                                                               "name fragment such as soprano; omitted = the vocal "
                                                               "line"},
        "notes": {"type": "string", "description": "The melody as note:beats tokens when there is no file, e.g. "
                                                   "'C4:1 D4:0.5 r:1' (r = rest)"},
        "bpm": {"type": "number", "description": "Tempo of notes (omitted = 100), or a tempo that replaces the score's "
                                                 "own"},
        "offset_s": {"type": "number", "description": "Where the melody starts in the recording, seconds; omitted = "
                                                      "found by alignment"},
        "tolerance_cents": {"type": "number", "minimum": 0,
                            "description": "A note within +- this many cents is in tune; 0 or omitted = "
                                           "the music.intonation_tolerance_cents setting"}}, "required": ["path"]}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace.scratch import scratch_dir
        from engine.domains.arts.music import intonation
        from engine.domains.arts.music.melody import load
        from engine.security.guards.user_files import render_preview

        settings = music_settings(context)
        melody = load(_path(arguments, context, "target", required=False), str(arguments.get("notes") or ""),
                      arguments.get("part") or None, float(arguments["bpm"]) if arguments.get("bpm") else None)
        top = max(1400.0, float(2 ** ((melody.high + 14 - 69) / 12) * float(settings.reference_a4)))
        recording = _path(arguments, context)
        track, _samples, _rate = _track(recording, context, fmax=min(top, 2000.0))
        tolerance = float(arguments.get("tolerance_cents") or settings.intonation_tolerance_cents)
        offset = float(arguments["offset_s"]) if arguments.get("offset_s") is not None else None
        result = intonation.compare(track, melody, float(settings.reference_a4), tolerance, offset)
        results = result.pop("_results")
        files = []
        try:
            chart = render_preview(_outputs_folder(context) / f"{recording.stem}_intonation.png",
                                   lambda out: intonation.chart(results, out, tolerance,
                                                                f"Intonation of {recording.name}"),
                                   scratch_dir(context))
            files.append(chart)
            result["chart"] = str(chart)
        except (OSError, ValueError) as exc:
            result["chart"] = f"not drawn: {exc}"
        return ToolResult(_json(result), files=files)
