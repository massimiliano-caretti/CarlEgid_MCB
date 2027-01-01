"""The FilmMediaTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.arts.film.tools.common import (
    ANALYSIS_TIMEOUT_S,
    IMAGE_SUFFIXES,
    _FilmTool,
    _ffmpeg,
    _found,
    _json,
    _loudness,
    _path,
    _prefix,
    _resolve_list,
    _run,
    _temp,
    extract_frame,
    probe,
)
from engine.domains.arts.film.tools.schemas_read import (
    MEDIA_DESCRIPTION, MEDIA_OPERATIONS, MEDIA_SCHEMA, READ_ANNOTATIONS,
)


# --------------------------------------------------------------------------- #
# Media measurements (read)
# --------------------------------------------------------------------------- #

MEDIA_ACTIONS = ("probe", "cuts", "cut_stats", "loudness", "beats", "sync", "frame_stats")


class FilmMediaTool(_FilmTool):
    name = "film_media"
    read_only = True
    path_arguments = ("path", "others", "music")
    description = MEDIA_DESCRIPTION
    input_schema = MEDIA_SCHEMA
    operations = MEDIA_OPERATIONS
    operation_key = "action"
    annotations = READ_ANNOTATIONS

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError

        action = str(arguments.get("action") or "probe")
        if action not in MEDIA_ACTIONS:
            raise FilmError(f"action must be one of {', '.join(MEDIA_ACTIONS)}")
        return getattr(self, f"_{action}")(arguments, context)

    def _probe(self, arguments: dict, context: ToolContext) -> ToolResult:
        return ToolResult(_json(probe(_path(arguments, context), context)))

    def detect_cuts(self, path: Path, arguments: dict, context: ToolContext) -> tuple[list[dict], str]:
        from engine.domains.arts.film import analysis

        if _found(context, "scenedetect"):
            threshold = float(arguments.get("threshold") or 27.0)
            return analysis.pyscenedetect_cuts(path, threshold), f"PySceneDetect ContentDetector (threshold {threshold:g})"
        program = _ffmpeg(context)
        threshold = float(arguments.get("threshold") or 10.0)
        run = _run(analysis.scdet_command(program, path, threshold), _prefix(context, program, [path]),
                   ANALYSIS_TIMEOUT_S, f"cut detection on {path.name}")
        return analysis.parse_scdet(run.stderr), f"ffmpeg scdet (threshold {threshold:g}%; PySceneDetect not installed)"

    def _cuts(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = _path(arguments, context)
        cuts, method = self.detect_cuts(path, arguments, context)
        return ToolResult(_json({"file": path.name, "cuts": cuts[:2000], "count": len(cuts), "by": method}))

    def _cut_stats(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import analysis

        path = _path(arguments, context)
        info = probe(path, context)
        cuts = arguments.get("cuts")
        method = "cuts given"
        if not cuts:
            found, method = self.detect_cuts(path, arguments, context)
            cuts = [c["time_s"] for c in found]
        result = analysis.cut_statistics([float(c) for c in cuts], float(info["duration_s"]))
        result["cuts_by"] = method
        return ToolResult(_json(result))

    def _loudness(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = _path(arguments, context)
        target = arguments.get("target_lufs")
        measured = _loudness(path, context, float(target) if target is not None else -23.0)
        measured.pop("_raw", None)
        result = {"file": path.name, **measured, "by": "ffmpeg loudnorm (EBU R128 / ITU-R BS.1770)",
                  "references": {"EBU R128 broadcast": -23.0, "ATSC A/85": -24.0, "web / YouTube": -14.0}}
        if target is not None and measured.get("integrated_lufs") is not None:
            result["gain_needed_db"] = round(float(target) - measured["integrated_lufs"], 2)
        return ToolResult(_json(result))

    def _beats(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.audio.decode import decode
        from engine.domains.arts.film import analysis

        music = _path(arguments, context, "music", required=False) or _path(arguments, context)
        program = _ffmpeg(context)
        signal = decode(music, 8_000_000, 1800.0, program, _prefix(context, program, [music]), ANALYSIS_TIMEOUT_S)
        grid = analysis.beat_grid(signal.samples, signal.rate, int(arguments.get("beats_per_bar") or 4))
        result = {"file": music.name, **{k: v for k, v in grid.items() if k not in ("beats", "downbeats")},
                  "beats_count": len(grid["beats"]), "beats": grid["beats"][:600],
                  "downbeats": grid["downbeats"][:200], "complete": signal.complete}
        if arguments.get("cuts"):
            result["snapped"] = analysis.snap_to_beats([float(c) for c in arguments["cuts"]], grid["beats"])
        if arguments.get("every_beats"):
            result["cut_points"] = analysis.cuts_every(grid["beats"], int(arguments["every_beats"]))[:600]
        return ToolResult(_json(result))

    def _sync(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.audio.decode import decode
        from engine.domains.arts.film import FilmError, analysis

        reference = _path(arguments, context)
        others = _resolve_list(arguments.get("others"), context)
        if not others:
            raise FilmError("give the other recordings to sync in others")
        program = _ffmpeg(context)
        window = float(arguments.get("max_offset_s") or 600.0)

        def load(path: Path):
            return decode(path, 16_000_000, 1800.0, program, _prefix(context, program, [path]), ANALYSIS_TIMEOUT_S,
                          analysis_rate=8000)

        ref = load(reference)
        results = []
        for other in others[:16]:
            signal = load(other)
            results.append({"file": other.name, **analysis.sync_offset(ref.samples, ref.rate, signal.samples,
                                                                       signal.rate, window)})
        return ToolResult(_json({"reference": reference.name, "results": results}))

    def _frame_stats(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import color

        path = _path(arguments, context)
        if path.suffix.lower() in IMAGE_SUFFIXES[:-2]:
            return ToolResult(_json({"file": path.name, **color.frame_stats(path)}))
        with _temp(context) as folder:
            frame = extract_frame(path, float(arguments.get("time_s") or 0.0), Path(folder) / "frame.png", context)
            stats = color.frame_stats(frame)
        return ToolResult(_json({"file": path.name, "time_s": float(arguments.get("time_s") or 0.0), **stats}))
